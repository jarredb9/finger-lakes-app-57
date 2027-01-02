# Implementation Plan: Harden Edge Function Caller Authentication and Client Token Forwarding for `search-wineries` and `get-winery-details`

**Tracking:** Issue [#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)  
**Architecture Decision:** [ADR-0016](../../../docs/adr/0016-edge-function-caller-auth-and-token-forwarding.md)  
**Specification Reference:** [spec.md](./spec.md)  

## Phase 1: Edge Function Shared Auth Gate & Config Parity (Strict TDD)

- [x] Task: Write failing Deno unit and security regression tests for `requireAuthenticatedUser`, `search-wineries`, and `get-winery-details` (TDD Red phase) [commit: 5197ca29]
    - [x] Extend `supabase/functions/_shared/auth.test.ts` (preserving existing `constantTimeEqual` and `verifyBearerSecret` tests) with unit tests for `requireAuthenticatedUser(req, corsHeaders)` covering:
        - Valid `Bearer <token>`, case-insensitive `bearer <token>`, and surrounding whitespace (`"  bearer  valid-token  "`).
        - HTTP `401` + `corsHeaders` for missing header, `Bearer`, `Bearer   `, `Basic ...`, embedded whitespace (`Bearer tok1 tok2`), embedded newline (`Bearer tok1\ntok2`), invalid/expired token response from `/auth/v1/user`, and `200` response missing `user.id`.
        - HTTP `500` + `corsHeaders` (without leaking env var names) when `SUPABASE_URL` is missing/blank or both `SUPABASE_ANON_KEY` and `SUPABASE_SERVICE_ROLE_KEY` are missing/blank.
        - Clean fallback to `SUPABASE_SERVICE_ROLE_KEY` when `SUPABASE_ANON_KEY` is empty (`""`) or whitespace (`"   "`).
        - HTTP `503` + `corsHeaders` when `/auth/v1/user` responds with `500` or `429`, or when `fetch` throws a network error.
    - [x] Expand `supabase/functions/tests/security-privacy.test.ts` for both `search-wineries` and `get-winery-details` to assert zero calls to `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, and `/rpc/bulk_upsert_wineries`—and zero `EdgeRuntime.waitUntil` background tasks scheduled on `get-winery-details`—across every `401`, `500`, and `503` rejection path.
    - [x] Add security regression assertions in `supabase/functions/tests/security-privacy.test.ts` verifying `corsHeaders` (`Access-Control-Allow-Origin`, `Access-Control-Allow-Headers` including `x-skip-sw-interception`) on `401`, `500`, and `503` responses, blank `Bearer   `, embedded-whitespace `Bearer tok1 tok2`, `Basic ...`, lowercase `bearer <valid-token>` acceptance, missing Supabase env vars (`500`), thrown/5xx `/auth/v1/user` fail-closed `503`, and unauthenticated `OPTIONS` preflight returning `200`.
    - [x] Execute `npm run test:functions` and confirm expected test failures (Red).
- [ ] Task: Implement `requireAuthenticatedUser` in `_shared/auth.ts` and refactor `search-wineries` and `get-winery-details` handlers (TDD Green phase)
    - [ ] Import `createClient` and `type User` from `'@supabase/supabase-js'` in `supabase/functions/_shared/auth.ts`, and add exported `requireAuthenticatedUser(req, corsHeaders)` enforcing:
        - Strict RFC 6750 Bearer parsing (`/^\s*Bearer\s+(\S+)\s*$/i`) rejecting blank and embedded-whitespace/newline tokens with HTTP `401` + `corsHeaders`.
        - Trimmed non-empty env fallback (`SUPABASE_ANON_KEY?.trim() || SUPABASE_SERVICE_ROLE_KEY?.trim()`) returning HTTP `500` + `corsHeaders` + `console.error` when `SUPABASE_URL` or both keys are missing/blank.
        - Stateless `createClient` options (`{ auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false }, global: { headers: { Authorization: \`Bearer ${token}\` } } }`) inside `try/catch`.
        - Differentiated fail-closed handling: `503` + `corsHeaders` + `console.error` for thrown exceptions or GoTrue infrastructure/retryable errors (`AuthRetryableFetchError`, `status === 0`, `status === 429`, `status >= 500`), and `401` + `corsHeaders` for invalid/expired tokens or missing `user.id` (strict user-JWT only, no `SUPABASE_SERVICE_ROLE_KEY` bypass).
    - [ ] Refactor `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts` to unify their `createClient` import to `'@supabase/supabase-js'` and replace their duplicated inline auth blocks with `requireAuthenticatedUser(req, corsHeaders)` immediately after the `OPTIONS` preflight branch and before request JSON parsing, downstream API/DB calls, or `EdgeRuntime.waitUntil` scheduling.
    - [ ] Follow `conductor/code_styleguides/typescript.md` (single quotes, explicit semicolons, no `as` assertions or `any`, no `_`-prefixed identifiers).
    - [ ] Execute `npm run test:functions`, `npm run lint`, and `npm run type-check` and confirm all checks pass (Green).
- [ ] Task: Align `supabase/config.ci.toml` with explicit `verify_jwt = true` declarations for `search-wineries` and `get-winery-details` [exempt: infra]
    - [ ] Add explicit `[functions.search-wineries]` (`verify_jwt = true`) and `[functions.get-winery-details]` (`verify_jwt = true`) blocks to `supabase/config.ci.toml` matching `supabase/config.toml` while keeping `[edge_runtime] enabled = false` for CI speed (live post-deploy verification tracked in #157).
    - [ ] Verify configuration parity and run `npm run lint`.
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Edge Function Shared Auth Gate & Config Parity' (Protocol in workflow.md)

## Phase 2: Client `invokeFunction` Token Forwarding, Fail-Fast Guard & Release Notes (Strict TDD)

- [ ] Task: Write failing Jest unit tests for `invokeFunction` session forwarding, fail-fast guard, and `401` normalization (TDD Red phase)
    - [ ] Create `lib/__tests__/utils/invoke-function.test.ts` mocking `@/utils/supabase/client` (`createClient`).
    - [ ] Add tests asserting that when `supabase.auth.getSession()` returns an active `access_token`, `invokeFunction` explicitly forwards `Authorization: Bearer <access_token>` to `supabase.functions.invoke(...)`.
    - [ ] Add tests asserting that non-empty caller-supplied `Authorization` or lowercase `authorization` headers in `options.headers` are preserved under a single key without overwriting or duplicating, and without mutating the caller's `options.headers` object.
    - [ ] Add tests asserting that blank/whitespace-only caller `authorization: '   '` headers are stripped case-insensitively and fall back to `session.access_token` when authenticated (or fail fast with `401` when unauthenticated).
    - [ ] Add tests asserting that when no session exists, `session.access_token` is blank, `supabase.auth` is absent, or `getSession()` returns an auth error / throws a non-network error, `invokeFunction` fails fast without calling `supabase.functions.invoke(...)` and returns `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }`.
    - [ ] Add tests asserting that when `getSession()` throws a network/fetch error, `invokeFunction` returns `{ data: null, error: { ..., isOffline: true } }` without calling `supabase.functions.invoke(...)`.
    - [ ] Add tests asserting that server-returned HTTP `401` errors from `supabase.functions.invoke(...)` (e.g., `FunctionsHttpError` with `context: { status: 401 }`) are normalized to include `status: 401`, `isUnauthorized: true`, and `message`.
    - [ ] Add tests covering offline short-circuit (`navigator.onLine === false`) and WebKit fetch/network error normalization (`isOffline: true`).
    - [ ] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/utils/invoke-function.test.ts` and confirm expected test failures (Red).
- [ ] Task: Harden `invokeFunction` in `lib/utils.ts` with explicit Bearer forwarding, fail-fast guard, and `401` normalization (TDD Green phase)
    - [ ] Update `invokeFunction` in `lib/utils.ts` to inspect `options?.headers` case-insensitively: preserve a non-empty caller `Authorization` header under its single key without duplicating, and strip blank/whitespace-only `authorization` keys before resolving `supabase.auth.getSession()`.
    - [ ] Wrap `supabase.auth.getSession()` in `try/catch` so network/fetch throws map to `isOffline: true` while auth errors, missing `supabase.auth`, or missing/blank `access_token` fail fast with `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }` without invoking the network.
    - [ ] Attach `Authorization: Bearer ${accessToken}` explicitly when an active trimmed session token exists and remove the legacy `headers['Authorization'] = ''` workaround.
    - [ ] Normalize server-returned HTTP `401` responses from `supabase.functions.invoke(...)` (`context?.status === 401` or `status === 401`) to include `status: 401`, `isUnauthorized: true`, and preserved `message`/`name`, while preserving offline detection and WebKit network error handling.
    - [ ] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/utils/invoke-function.test.ts hooks/__tests__/use-winery-search.test.ts hooks/__tests__/use-winery-search-edge.test.ts lib/stores/__tests__/wineryStore.test.ts`, `npm run type-check`, and `npm run lint` and confirm all checks pass (Green).
- [ ] Task: Record Issue #134 Edge Function caller auth and client forwarding hardening in `CHANGELOG.md` [exempt: docs]
    - [ ] Add a concise, past-tense bullet under `## [Unreleased]` → `### Security` in `CHANGELOG.md` citing `[#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)` and `[ADR-0016](docs/adr/0016-edge-function-caller-auth-and-token-forwarding.md)` per Keep a Changelog standards in `AGENTS.md`.
    - [ ] Verify documentation diff with `git diff --name-only` and confirm full unit test suite passes (`./scripts/containers/run-jest-container.sh` and `npm run test:functions`).
- [ ] Task: Conductor - User Manual Verification 'Phase 2: Client Token Forwarding, Fail-Fast Guard & Release Notes' (Protocol in workflow.md)
