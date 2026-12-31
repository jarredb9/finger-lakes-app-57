# Specification: Winery Operational Hours Deadlock, Client Masks, Persistence & Non-Blocking Enrichment

**Track Type:** Bug Fix  
**GitHub Issue:** [#75 — PWA Hours Population Issue](https://github.com/jarredb9/finger-lakes-app-57/issues/75)  
**ADR Reference:** [ADR-0015](../../../docs/adr/0015-tri-state-operational-hours-and-non-blocking-enrichment.md), [ADR-0007](../../../docs/adr/0007-security-invoker-rpc-boundary-and-catalog-immutability.md), [ADR-0014](../../../docs/adr/0014-multi-phase-migration-verification-and-reconciliation-policy.md)  
**Priority:** P0  

## 1. Overview & Problem Statement

Wineries in Standalone Mode (iOS PWA) and Browser Mode frequently render `"Hours Unavailable"` even with strong connectivity and valid hours listed on Google Maps. Five compounding root causes drive this regression:

1. **PostgreSQL `'null'::jsonb` Write-Path Clobbering (`bulk_upsert_wineries` & `search-wineries`):** `supabase/migrations/20260901000000_fix_winery_ratings_and_staleness.sql` extracts `(winery_record->'opening_hours')` and merges via `COALESCE(EXCLUDED.opening_hours, wineries.opening_hours)`. Because `normalizeGooglePlaceV1` emits `"opening_hours": null` (and `"reviews": []`, `"photo_references": null`) on every `basic` text search in `search-wineries`, Postgres evaluates `->'opening_hours'` as JSON `'null'::jsonb` (not SQL `NULL`), which satisfies `IS NOT NULL` and actively overwrites valid `opening_hours` with `'null'::jsonb` (and clobbers `reviews`, `photo_references`, and `generative_summary`).
2. **Edge Function Cache Deadlock (`shouldEnrich`):** `supabase/functions/_shared/enrichment.ts` checks reviews, ratings, summary, and photos, but never checks `opening_hours`. ~120 production wineries with `enrichment_tier = 'enriched'`, fresh `last_enriched_at` (< 30 days), and `opening_hours = null` (e.g., Apple Barrel Orchards and Cidery, `ChIJQ_IxOxTk0IkRWI6QW8-DdF0`) are permanently stuck returning cached `null` rows.
3. **Missing Client Field Masks, SDK Serialization & Merge-Wipe Race:** `lib/constants/google-maps.ts` omits `places.regularOpeningHours`, `places.websiteUri`, and `places.internationalPhoneNumber` from `ENRICHMENT_FIELD_MASK` (and omits `places.rating`, `places.userRatingCount` from `ESSENTIALS_FIELD_MASK`). Additionally, Maps JS SDK `Place.fetchFields` expects `websiteURI` (uppercase `URI`), returns `regularOpeningHours` as a prototype-getter class instance, and `standardizeWineryData` (`mergeField`) allows an incoming legacy enriched DB row with `opening_hours: null` to overwrite valid cached SDK hours.
4. **Unlisted Hours Ambiguity & Cache Purge:** Legitimately unlisted wineries where Google Places API v1 returns no `regularOpeningHours` (e.g., Hunt Country Vineyards, `ChIJ6YT9okj90IkRkH1JaQGwtzw`) are indistinguishable from deadlocked/missing records (`opening_hours: null`), risking infinite re-enrichment loops and Zustand persistence purges.
5. **Synchronous Gemini AI Latency:** `supabase/functions/get-winery-details/index.ts` synchronously awaits `generateGeminiSummary` (15–30s on cold starts) before saving and returning Google Places `opening_hours`, even when a valid `generative_summary` already exists on the record.

## 2. Functional Requirements

### FR-1: Explicit Tri-State `opening_hours_status` Schema, JSONB Non-Clobbering & RPC Support
- Add a nullable `opening_hours_status text` column on `public.wineries` via a local expand-and-contract migration (ADR-0014 compliant) with:
  - Preceding idempotent data-reconciliation statements that:
    1. Normalize any existing `'null'::jsonb`, `'{}'::jsonb`, non-object, or empty `opening_hours` JSONB values (lacking non-empty `periods`, `weekday_text`, or `weekdayDescriptions`) to SQL `NULL` while leaving valid rows untouched.
    2. Normalize any invalid `opening_hours_status` values to `NULL` without mutating valid deadlocked rows.
  - An idempotent `DO $$ ... pg_constraint ...` `CHECK` constraint permitting `NULL`, `'available'`, or `'unlisted'`:
    - `NULL`: Un-enriched or legacy deadlocked row (eligible for lazy auto-healing if `opening_hours` is missing).
    - `'available'`: Structured `opening_hours` payload with non-empty `periods` or `weekday_text`/`weekdayDescriptions` is present.
    - `'unlisted'`: An authoritative `enriched` Google Places API v1 fetch confirmed no `regularOpeningHours`.
- Keep `opening_hours` strictly pure Google Places `regularOpeningHours` JSONB (`NULL` when absent; no synthetic keys).
- Update `public.bulk_upsert_wineries(jsonb[])` (preserving `SECURITY DEFINER`, `SET search_path TO 'public', 'auth', 'pg_temp'`, and explicit `REVOKE ALL ... FROM PUBLIC, anon, authenticated; GRANT EXECUTE ... TO service_role;` per ADR-0007):
  - **JSONB `'null'::jsonb` Hygiene:** Convert `'null'::jsonb` to SQL `NULL` on extract across all JSONB columns (`opening_hours`, `reviews`, `generative_summary`, `neighborhood_summary`, `editorial_summary`, `photo_references`, `parking_options`, `accessibility_flags`, `varietals`).
  - **Opening Hours & Status Reconciliation:**
    - Treat incoming `opening_hours` as valid only when it is a JSON object (`jsonb_typeof = 'object'`) containing a non-empty `periods`, `weekday_text`, or `weekdayDescriptions` array; normalize invalid/empty payloads to SQL `NULL`.
    - When valid incoming `opening_hours` is present: store it and set `opening_hours_status = 'available'`.
    - When `EXCLUDED.enrichment_tier = 'enriched'` AND `EXCLUDED.opening_hours_status = 'unlisted'` AND valid incoming `opening_hours` is absent: clear `wineries.opening_hours` to SQL `NULL` and set `opening_hours_status = 'unlisted'` (preventing stale removed schedules from displaying misleading Open/Closed badges).
    - Otherwise (e.g., `basic` searches where `opening_hours_status IS NULL`): preserve existing `wineries.opening_hours` and `wineries.opening_hours_status` without clobbering.
  - **Reviews Non-Clobbering:** Update `reviews` only when `EXCLUDED.reviews IS NOT NULL` AND (`EXCLUDED.enrichment_tier = 'enriched'` OR `jsonb_array_length(EXCLUDED.reviews) > 0`), preventing `basic` searches from overwriting existing reviews with `'[]'::jsonb` while allowing `enriched` zero-review wineries to persist `'[]'::jsonb`.
- Update `public.get_winery_details_by_id(integer)` (preserving `SECURITY INVOKER`, `SET search_path TO 'public', 'pg_temp'`, and explicit `REVOKE ALL ... FROM PUBLIC, anon; GRANT EXECUTE ... TO authenticated, service_role;` per ADR-0007) to include `opening_hours_status text` in `RETURNS TABLE` and `SELECT`.
- No bulk production DML backfill of existing deadlocked rows; existing ~120 rows heal lazily on demand via `shouldEnrich`.

### FR-2: Edge Function Auto-Healing & Unlisted Status Normalization
- Add a shared `hasValidOpeningHours(openingHours)` predicate checking that `openingHours` is a non-null object with a non-empty `periods` array or non-empty `weekday_text` / `weekdayDescriptions` array (returning `false` for `null`, `{}`, empty arrays, or `{ open_now }`-only objects).
- Update `shouldEnrich(winery)` in `supabase/functions/_shared/enrichment.ts`:
  - Return `true` when `!hasValidOpeningHours(winery.opening_hours) && winery.opening_hours_status !== 'unlisted'` (auto-heals deadlocked `null`/empty rows lazily).
  - Return `false` for fresh (< 30 days) enriched rows with `opening_hours_status === 'unlisted'` (prevents infinite re-enrichment loops; re-checks after 30-day staleness).
  - Return `false` for legacy fresh enriched rows that already have valid `opening_hours` even if `opening_hours_status` is `null`.
- Update `normalizeGooglePlaceV1` in `supabase/functions/_shared/normalization.ts`:
  - `tier === 'enriched'`: emit `opening_hours_status = 'available'` when `hasValidOpeningHours(place.regularOpeningHours)`, else `opening_hours = null` and `opening_hours_status = 'unlisted'`.
  - `tier === 'basic'`: emit `opening_hours_status = 'available'` if valid hours are present, else `opening_hours = null` and `opening_hours_status = null` (never falsely stamp `'unlisted'` from basic searches).
  - Emit `reviews: place.reviews ? ... : (tier === 'enriched' ? [] : null)` so unrequested `basic` searches emit `null` instead of empty `[]`.

### FR-3: Fast-Path & Non-Blocking Gemini Enrichment in `get-winery-details`
- Refactor `supabase/functions/get-winery-details/index.ts` into three explicit paths after fetching fresh Google Places v1 data:
  1. **Fresh (< 30d) Auto-Heal with Existing Valid `generative_summary`:** Skip invoking `generateGeminiSummary`, preserve existing `generative_summary`, `vibe_tags`, and `varietals`, stamp `last_enriched_at = new Date().toISOString()`, upsert via `bulk_upsert_wineries`, and return HTTP `200` immediately (without `ai_enrichment_pending`).
  2. **Missing `generative_summary` (Brand-New or Previously Failed Gemini):** Persist Google Places data (`opening_hours`, `opening_hours_status`, ratings, amenities, photos) immediately via `bulk_upsert_wineries` with `last_enriched_at = null`, return HTTP `200` immediately with transient non-persisted `ai_enrichment_pending: true`, and dispatch Gemini summarization (with privacy-filtered `is_private = false` / `ai_enabled = true` app reviews) asynchronously via `EdgeRuntime.waitUntil`. On Gemini success, persist `generative_summary`, `vibe_tags`, `varietals`, and `last_enriched_at = new Date().toISOString()` via a **targeted `UPDATE` on `public.wineries`** (`WHERE google_place_id = placeId`) so concurrent column updates cannot be clobbered. On Gemini failure, log a warning and leave `last_enriched_at = null` without writing fallback boilerplate.
  3. **Stale (> 30d) Refresh with Existing Valid `generative_summary`:** Persist fresh Google Places data immediately via `bulk_upsert_wineries`, preserving existing `generative_summary` and stamping `last_enriched_at = new Date().toISOString()` immediately (preventing repeated Google Places billing during Gemini outages), return HTTP `200` immediately with transient `ai_enrichment_pending: true`, and opportunistically run Gemini in `EdgeRuntime.waitUntil` updating `generative_summary`, `vibe_tags`, and `varietals` via targeted `UPDATE` on success (logging a warning without rolling back `last_enriched_at` on failure).
- Expose a deterministic runtime seam reading `(globalThis as { EdgeRuntime?: { waitUntil?: (p: Promise<unknown>) => void } }).EdgeRuntime?.waitUntil`, falling back to a `.catch`-guarded background promise when undefined, so Deno unit tests can stub `EdgeRuntime.waitUntil` and `await` background tasks deterministically without async-op leaks.

### FR-4: Client Field Masks, Autocomplete SDK Mapping & Standardizer Merge Protection
- Update `lib/constants/google-maps.ts`:
  - Add `'places.rating'` and `'places.userRatingCount'` to `ESSENTIALS_FIELD_MASK` for full parity with server `supabase/functions/_shared/google-maps.ts`.
  - Add `'places.regularOpeningHours'`, `'places.websiteUri'`, and `'places.internationalPhoneNumber'` to `ENRICHMENT_FIELD_MASK`.
- Update `fieldMapping` in `hooks/use-places-autocomplete-session.ts` to map `'websiteUri': 'websiteURI'` so Maps JS SDK `Place.fetchFields` receives the exact SDK field name.
- Update `mapSdkPlaceToV1Place` in `lib/utils/places-mapper.ts`:
  - Read `place.websiteURI || place.websiteUri || place.website || null`.
  - Explicitly serialize Maps JS SDK `place.regularOpeningHours` (class instance with prototype getters) into a plain JSON object (using `.toJSON?.()` or explicit extraction of `periods` and `weekdayDescriptions`/`weekday_text`).
  - Emit `opening_hours_status: hasValidHours ? 'available' : 'unlisted'` when hours were requested (default `options.hoursRequested = true`, emitting `null` when explicitly `false`).
  - Emit `last_enriched_at: null` so `handlePlaceSelect` → `ensureWineryDetails` still hydrates Postgres persistence and Gemini insights cleanly.
- Update `lib/types.ts` (`OpeningHoursStatus = 'available' | 'unlisted'`) and `standardizeWineryData` in `lib/utils/winery.ts`:
  - Propagate and merge `opening_hours_status` (preventing `basic` markers from downgrading `'available'` or `'unlisted'`).
  - Guard `openingHours` merge so an incoming `opening_hours: null` ONLY clears existing valid cached `openingHours` when incoming `opening_hours_status === 'unlisted'` (preventing legacy deadlocked DB rows from wiping valid Autocomplete hours during modal open).

### FR-5: Client Store Revalidation, Deduplication, Cooldown & Persistence Resilience
- Update `lib/stores/wineryStore.ts`:
  - Recognize resolved hours when either `hasValidOpeningHours(openingHours)` (including `periods`-only 24/7 records) OR `opening_hours_status === 'unlisted'`.
  - **Foreground In-Flight Deduplication:** Deduplicate concurrent foreground `ensureWineryDetails(placeId)` calls via an in-memory promise map (e.g., parallel trip stop hydration in `tripFetchHelpers.ts`), and only clear `loadingWineryId` if it still matches the finishing `placeId`.
  - **Auto-Healing & Unlisted No-Loop:** Trigger `get-winery-details` for deadlocked cached/DB rows where hours are missing and `opening_hours_status !== 'unlisted'`, and do not trigger re-enrichment loops for fresh confirmed `'unlisted'` wineries.
  - **Pending Background AI Cooldown & Bounded DB Hydration:** Track an in-memory `pendingAiEnrichment: Record<string, number>` map (`placeId -> expiryEpochMs`, 60s TTL, excluded from IndexedDB `partialize`) populated when `get-winery-details` returns `ai_enrichment_pending: true`:
    1. Suppresses redundant `get-winery-details` invocations during the 60s cooldown once hours are resolved.
    2. Exposes pending state so `WineryAIInsightsCard` renders its loading skeleton instead of `"No AI summaries generated yet."` or a false `"Service Limited"` error banner while Gemini runs.
    3. Schedules bounded DB-only polls via `get_winery_details_by_id` (at 4s, 10s, and 20s — canceling early once `generative_summary` arrives or store resets / modal closes) to hydrate finished Gemini summaries in-place without re-invoking the Edge Function.
  - **Zustand `persist` (`version: 3`):** Keep persist at `version: 3`; update the `version < 2` migration guard to retain enriched/full records when `w.opening_hours_status === 'unlisted'` instead of purging them from IndexedDB cache (existing v3 caches heal missing hours lazily on open via `ensureWineryDetails`).

### FR-6: UI Schedule Fallback & 24/7 Resilience Hardening
- Update `getDailyHoursForDate` in `lib/utils/opening-hours.ts` to synthesize `"Open 24 hours"` when `weekday_text` is absent and `periods` represents a 24/7 schedule (`periods.length === 1`, `open.day === 0`, `parseTime(open) === 0`, `!close`).
- Update `components/winery/winery-info-card.tsx`:
  - Keep `isOpenNow(winery.openingHours)` authoritative for the status badge (`"Open Now"`, `"Closed"`, `"Hours Unavailable"`).
  - Render daily schedule text + weekly dropdown toggle only when `weekday_text` is non-empty OR `getDailyHoursForDate` returns a readable schedule (e.g., `"Open 24 hours"`).
  - Fall back to the direct `"Visit website for hours →"` link (`data-testid="schedule-fallback-website"`) whenever `!isLoading && winery.website` and no readable daily schedule exists (covering `openingHours: null`, confirmed `'unlisted'`, and partial `{ open_now }` objects without contradicting 24/7 `"Open Now"`).
  - Guard `new URL(winery.website)` on the email button against malformed URLs lacking a protocol.
- Update `components/winery/winery-ai-insights-card.tsx` to check `pendingAiEnrichment` from `wineryStore` so a winery awaiting background `waitUntil` Gemini completion displays the loading skeleton rather than `"No AI summaries generated yet."` or `"Service Limited"`.

## 3. Non-Functional Requirements & Invariants
- **Domain Terminology (`GLOSSARY.md`):** Preserve canonical Operational Status (`Open Now`, `Closed`, `Hours Unavailable`) and Tri-State Operational Hours Status (`'available'`, `'unlisted'`, `null`); never coerce indeterminate or unlisted hours to `"Closed"`.
- **Database Safety (`AGENTS.md`, ADR-0007, ADR-0014):** Develop and verify migrations strictly locally (`npm run db:lint:migrations`, `npm run db:verify-migrations`, `npm run db:verify-advisor`, `npm run db:reset`). Zero mutations against remote Supabase (`jfsxclrdxmvftxacjuqf`).
- **Coordinate & Data Standardization:** All winery payloads continue passing through `standardizeWineryData` in `lib/utils/winery.ts`.
- **Backward Compatibility:** Expand-and-contract DDL ensures currently running clients remain unaffected by the new nullable column and expanded RPC return table.

## 4. Acceptance Criteria
- [ ] Local migration adds `opening_hours_status` with ADR-0014 reconciliation (converting `'null'::jsonb` / `'{}'::jsonb` `opening_hours` to SQL `NULL` and guarding the `CHECK` constraint), updates `bulk_upsert_wineries` (with `'null'::jsonb` hygiene, reviews non-clobbering, and `'available'`/`'unlisted'` transition rules) and `get_winery_details_by_id`, and passes `npm run db:lint:migrations`, `npm run db:verify-migrations`, `npm run db:verify-advisor`, and `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts`.
- [ ] `shouldEnrich(winery)` returns `true` for enriched rows with `opening_hours: null` (or empty `{}`) and `opening_hours_status: null`, and `false` for fresh enriched rows with `opening_hours_status: 'unlisted'`.
- [ ] `search-wineries` (`basic` tier) never clobbers existing `opening_hours`, `opening_hours_status`, or `reviews` with `'null'::jsonb` or `'[]'::jsonb`.
- [ ] `get-winery-details` skips Gemini on fresh auto-heal with an existing valid `generative_summary`, and immediately persists & returns Places hours with `ai_enrichment_pending: true` while executing missing-summary or stale (>30d) Gemini updates via `EdgeRuntime.waitUntil` targeted `UPDATE`.
- [ ] `usePlacesAutocompleteSession` requests `rating`, `userRatingCount`, `regularOpeningHours`, `websiteURI`, and `internationalPhoneNumber`, and `mapSdkPlaceToV1Place` serializes SDK hours into plain JSON, hydrates `opening_hours`, `opening_hours_status`, and `website`, and sets `last_enriched_at: null`.
- [ ] `standardizeWineryData` prevents legacy deadlocked DB rows (`opening_hours: null, opening_hours_status: null`) from wiping valid cached `openingHours`.
- [ ] `wineryStore` deduplicates concurrent foreground `ensureWineryDetails` calls, caches confirmed `'unlisted'` wineries without re-enrichment loops or persistence purge, and manages 60s `pendingAiEnrichment` cooldown + bounded DB-only hydration polls.
- [ ] `WineryInfoCard` renders `"Open 24 hours"` for 24/7 `periods`-only schedules, renders `"Hours Unavailable"` + `schedule-fallback-website` whenever readable hours are unavailable, and guards `new URL(winery.website)`; `WineryAIInsightsCard` shows its loading skeleton while `ai_enrichment_pending` is active.
- [ ] All verification suites pass:
  - `npm run test:functions`
  - `npm run db:lint:migrations && npm run db:verify-migrations && npm run db:verify-advisor`
  - `npm run test:integration:container -- lib/services/__tests__/supabase-rpc.integration.test.ts`
  - `npm run test:container -- lib/__tests__/constants/google-maps.test.ts hooks/__tests__/use-places-autocomplete-session.test.ts lib/utils/__tests__/places-mapper.test.ts lib/utils/__tests__/winery.test.ts lib/utils/__tests__/opening-hours.test.ts lib/stores/__tests__/wineryStore.test.ts lib/stores/__tests__/wineryStore.enrichment.test.ts lib/stores/__tests__/wineryStore.persist.test.ts components/winery/__tests__/winery-info-card.test.tsx components/winery/__tests__/winery-ai-insights-card.test.tsx`
  - `./scripts/containers/run-e2e-container.sh webkit e2e/winery-hours-resilience.spec.ts`

## 5. Out of Scope
- Executing DDL or DML directly against remote production Supabase (`jfsxclrdxmvftxacjuqf`).
- Batch-backfilling the ~120 existing production rows via script or migration DML.
- Adding `opening_hours` or `opening_hours_status` to `get_map_markers` (map pins intentionally remain lightweight).
- Changing `shouldEnrich`'s `!winery.primary_photo_reference` check for photo-less wineries (tracked separately in [#191](https://github.com/jarredb9/finger-lakes-app-57/issues/191)).
