# Specification: Winery Operational Hours Deadlock, Client Masks, Persistence & Non-Blocking Enrichment

**Track Type:** Bug Fix  
**GitHub Issue:** [#75 — PWA Hours Population Issue](https://github.com/jarredb9/finger-lakes-app-57/issues/75)  
**Priority:** P0  

## 1. Overview & Problem Statement

Wineries in Standalone Mode (iOS PWA) and Browser Mode frequently render `"Hours Unavailable"` even with strong connectivity and valid hours listed on Google Maps. Four compounding root causes drive this regression:

1. **Edge Function Cache Deadlock (`shouldEnrich`):** `supabase/functions/_shared/enrichment.ts` checks reviews, ratings, summary, and photos, but never checks `opening_hours`. ~120 production wineries with `enrichment_tier = 'enriched'`, fresh `last_enriched_at` (< 30 days), and `opening_hours = null` (e.g., Apple Barrel Orchards and Cidery, `ChIJQ_IxOxTk0IkRWI6QW8-DdF0`) are permanently stuck returning cached `null` rows.
2. **Missing Client Field Masks & SDK Field Name Mismatch:** `lib/constants/google-maps.ts` omits `places.regularOpeningHours`, `places.websiteUri`, and `places.internationalPhoneNumber`. Additionally, Google Maps JS SDK `Place.fetchFields` expects `websiteURI` (uppercase `URI`), while `usePlacesAutocompleteSession` and `mapSdkPlaceToV1Place` do not map `websiteUri -> websiteURI`.
3. **Unlisted Hours Ambiguity & Cache Purge:** Legitimately unlisted wineries where Google Places API v1 returns no `regularOpeningHours` (e.g., Hunt Country Vineyards, `ChIJ6YT9okj90IkRkH1JaQGwtzw`) are indistinguishable from deadlocked/missing records (`opening_hours: null`), risking infinite re-enrichment loops and Zustand persistence purges.
4. **Synchronous Gemini AI Latency:** `supabase/functions/get-winery-details/index.ts` synchronously awaits `generateGeminiSummary` (15–30s on cold starts) before saving and returning Google Places `opening_hours`, even when a valid `generative_summary` already exists on the record.

## 2. Functional Requirements

### FR-1: Explicit Tri-State `opening_hours_status` Schema & RPC Support
- Add a nullable `opening_hours_status text` column on `public.wineries` via a local expand-and-contract migration (ADR-0014 compliant) with an idempotent `CHECK` constraint permitting `NULL`, `'available'`, or `'unlisted'`.
  - `NULL`: Un-enriched or legacy deadlocked row (eligible for lazy auto-healing if `opening_hours` is missing).
  - `'available'`: Structured `opening_hours` payload is present.
  - `'unlisted'`: Google Places API v1 confirmed no `regularOpeningHours` during an `enriched` fetch.
- Keep `opening_hours` strictly pure Google Places `regularOpeningHours` JSONB (`NULL` when absent; no synthetic keys).
- Update `public.bulk_upsert_wineries(jsonb[])` (preserving `SECURITY DEFINER`, `SET search_path TO 'public', 'auth', 'pg_temp'`, and `service_role`-only execute grant):
  - When `EXCLUDED.opening_hours` is non-null, store it and set `opening_hours_status = 'available'`.
  - When `EXCLUDED.opening_hours_status = 'unlisted'` and existing `wineries.opening_hours IS NULL`, store `opening_hours_status = 'unlisted'`.
  - Otherwise preserve existing `opening_hours_status` via `COALESCE`.
- Update `public.get_winery_details_by_id(integer)` (preserving `SECURITY INVOKER` and `SET search_path TO 'public', 'pg_temp'`) to include `opening_hours_status text` in `RETURNS TABLE` and `SELECT`.
- No bulk production DML backfill of existing deadlocked rows; existing ~120 rows heal lazily on demand via `shouldEnrich`.

### FR-2: Edge Function Auto-Healing & Unlisted Status Normalization
- Add a shared `hasValidOpeningHours(openingHours)` predicate checking non-empty `periods` or `weekday_text` / `weekdayDescriptions`.
- Update `shouldEnrich(winery)` in `supabase/functions/_shared/enrichment.ts`:
  - Return `true` when `!hasValidOpeningHours(winery.opening_hours) && winery.opening_hours_status !== 'unlisted'` (auto-heals deadlocked `null`/empty rows lazily).
  - Return `false` for fresh (< 30 days) enriched rows with `opening_hours_status === 'unlisted'` (prevents infinite re-enrichment loops; re-checks after 30-day staleness).
  - Return `false` for legacy fresh enriched rows that already have valid `opening_hours` even if `opening_hours_status` is `null`.
- Update `normalizeGooglePlaceV1` in `supabase/functions/_shared/normalization.ts`:
  - `tier === 'enriched'`: emit `opening_hours_status = 'available'` when `hasValidOpeningHours(place.regularOpeningHours)`, else `opening_hours = null` and `opening_hours_status = 'unlisted'`.
  - `tier === 'basic'`: emit `opening_hours_status = 'available'` if hours are present, else `opening_hours_status = null` (never falsely stamp `'unlisted'` from basic searches).

### FR-3: Fast-Path & Non-Blocking Gemini Enrichment in `get-winery-details`
- In `supabase/functions/get-winery-details/index.ts`:
  - **Existing Summary Fast-Path:** If the cached Postgres row already has a valid non-empty `generative_summary`, skip invoking `generateGeminiSummary`, preserve existing `generative_summary`, `vibe_tags`, and `varietals`, stamp `last_enriched_at = new Date().toISOString()`, upsert via `bulk_upsert_wineries`, and return immediately with fresh Google Places hours.
  - **Missing Summary Non-Blocking Path:** When no valid `generative_summary` exists (e.g., brand-new winery or previously failed Gemini), persist Google Places data (`opening_hours`, `opening_hours_status`, ratings, amenities, photos) immediately with `last_enriched_at = null` and return HTTP `200` immediately so Operational Hours render without waiting 15–30s for Gemini.
  - Dispatch Gemini summarization (including privacy-filtered `is_private = false` / `ai_enabled = true` app reviews) asynchronously via `EdgeRuntime.waitUntil(...)` (with a clean fallback/seam for Deno unit tests). On Gemini success, upsert `generative_summary`, `vibe_tags`, `varietals`, and `last_enriched_at = new Date().toISOString()`. On Gemini failure, log a warning and leave `last_enriched_at = null` without writing fallback boilerplate.

### FR-4: Client Field Masks, Autocomplete SDK Mapping & Standardizer
- Update `ENRICHMENT_FIELD_MASK` in `lib/constants/google-maps.ts` to include `'places.regularOpeningHours'`, `'places.websiteUri'`, and `'places.internationalPhoneNumber'`.
- Update `fieldMapping` in `hooks/use-places-autocomplete-session.ts` to map `'websiteUri': 'websiteURI'` so Maps JS SDK `Place.fetchFields` receives the exact SDK field name.
- Update `mapSdkPlaceToV1Place` in `lib/utils/places-mapper.ts` to read `place.websiteURI` as well as `place.websiteUri || place.website`, and emit `opening_hours_status: hasValidHours ? 'available' : 'unlisted'` for enriched SDK place results.
- Update `lib/types.ts` (`OpeningHoursStatus = 'available' | 'unlisted'`) and `standardizeWineryData` in `lib/utils/winery.ts` to propagate and merge `opening_hours_status` (preventing basic markers from downgrading `'available'` or `'unlisted'`).

### FR-5: Client Store Revalidation & Persistence Resilience
- Update `lib/stores/wineryStore.ts`:
  - Recognize resolved hours when either `hasValidOpeningHours(openingHours)` (including `periods`-only 24/7 records) OR `opening_hours_status === 'unlisted'`.
  - In `ensureWineryDetails`:
    - Do not trigger re-enrichment loops for confirmed `'unlisted'` wineries.
    - Trigger `get-winery-details` for deadlocked cached/DB rows where hours are missing and `opening_hours_status !== 'unlisted'`.
    - Prevent tight client re-fetch loops when `get-winery-details` has just returned fresh Places hours while background Gemini summarization is still running in `EdgeRuntime.waitUntil`.
  - In Zustand `persist.migrate` (`version < 2` migration guard): preserve enriched/full records when `w.opening_hours_status === 'unlisted'` instead of purging them from IndexedDB cache.

### FR-6: UI Schedule Fallback Hardening
- In `components/winery/winery-info-card.tsx`, ensure that whenever readable schedule lines (`weekday_text`) are absent (whether `openingHours` is `null`, confirmed `'unlisted'`, or a partial object with only `open_now`) and `!isLoading`:
  - Status renders `"Hours Unavailable"` with neutral indicator (never `"Closed"`).
  - Direct fallback link (`data-testid="schedule-fallback-website"`) to `winery.website` renders whenever `winery.website` is present.

## 3. Non-Functional Requirements & Invariants
- **Domain Terminology (`CONTEXT.md`):** Preserve canonical Operational Status (`Open Now`, `Closed`, `Hours Unavailable`); never coerce indeterminate or unlisted hours to `"Closed"`.
- **Database Safety (`AGENTS.md`, ADR-0014):** Develop and verify migrations strictly locally (`npm run db:lint:migrations`, `npm run db:verify-migrations`, `npm run db:reset`). Zero mutations against remote Supabase (`jfsxclrdxmvftxacjuqf`).
- **Coordinate & Data Standardization:** All winery payloads continue passing through `standardizeWineryData` in `lib/utils/winery.ts`.
- **Backward Compatibility:** Expand-and-contract DDL ensures currently running clients remain unaffected by the new nullable column and expanded RPC return table.

## 4. Acceptance Criteria
- [ ] Local migration adds `opening_hours_status` with ADR-0014 reconciliation + idempotent CHECK constraint, updates `bulk_upsert_wineries` and `get_winery_details_by_id`, and passes `npm run db:lint:migrations`, `npm run db:verify-migrations`, and `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts`.
- [ ] `shouldEnrich(winery)` returns `true` for enriched rows with `opening_hours: null` and `opening_hours_status: null`, and `false` for fresh enriched rows with `opening_hours_status: 'unlisted'`.
- [ ] `get-winery-details` skips Gemini when a valid `generative_summary` exists, and immediately persists & returns Places hours while running missing-summary Gemini work via `EdgeRuntime.waitUntil`.
- [ ] `usePlacesAutocompleteSession` requests `regularOpeningHours`, `websiteURI`, and `internationalPhoneNumber`, and `mapSdkPlaceToV1Place` hydrates `opening_hours`, `opening_hours_status`, and `website`.
- [ ] `wineryStore` caches confirmed `'unlisted'` wineries without re-enrichment loops or persistence purge.
- [ ] `WineryInfoCard` renders `"Hours Unavailable"` with direct `winery.website` fallback link whenever readable hours are unavailable.
- [ ] All verification suites pass:
  - `npm run test:functions`
  - `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts`
  - `npm run test:container -- lib/__tests__/constants/google-maps.test.ts hooks/__tests__/use-places-autocomplete-session.test.ts lib/utils/__tests__/places-mapper.test.ts lib/utils/__tests__/winery.test.ts lib/stores/__tests__/wineryStore.test.ts lib/stores/__tests__/wineryStore.enrichment.test.ts lib/stores/__tests__/wineryStore.persist.test.ts components/winery/__tests__/winery-info-card.test.tsx`
  - `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts`

## 5. Out of Scope
- Executing DDL or DML directly against remote production Supabase (`jfsxclrdxmvftxacjuqf`).
- Batch-backfilling the ~120 existing production rows via script or migration DML.
- Adding `opening_hours` or `opening_hours_status` to `get_map_markers` (map pins intentionally remain lightweight).
