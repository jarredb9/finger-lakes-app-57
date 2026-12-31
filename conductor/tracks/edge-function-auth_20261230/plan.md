# Implementation Plan: Harden Edge Function Caller Authentication and Client Token Forwarding for `search-wineries` and `get-winery-details`

**Tracking:** Issue [#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)  
**Specification Reference:** [spec.md](./spec.md)  

## Phase 1: Edge Function Shared Auth Gate & Config Parity (Strict TDD)

- [ ] Task: Write failing Deno unit and security regression tests for `requireAuthenticatedUser`, `search-wineries`, and `get-winery-details` (TDD Red phase)
    - [ ] Add unit tests in `supabase/functions/_shared/auth.test.ts` for `requireAuthenticatedUser(req, corsHeaders)` covering valid `Bearer <token>`, case-insensitive `bearer <token>`, missing/malformed/blank `Bearer   `/non-Bearer (`Basic`) headers, missing `SUPABASE_URL` or API key env vars, invalid/expired token responses from `/auth/v1/user`, and thrown `fetch` errors (all failing closed with HTTP `401` and `corsHeaders`).
    - [ ] Expand `supabase/functions/tests/security-privacy.test.ts` for both `search-wineries` and `get-winery-details` to assert zero calls to `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, and `/rpc/bulk_upsert_wineries` on every `401` rejection path.
    - [ ] Add security regression assertions in `supabase/functions/tests/security-privacy.test.ts` verifying `corsHeaders` (`Access-Control-Allow-Origin`, `Access-Control-Allow-Headers` including `x-skip-sw-interception`) on `401` responses, blank `Bearer   ` and `Basic ...` rejection, lowercase `bearer <valid-token>` acceptance, thrown `/auth/v1/user` error fail-closed `401`, and unauthenticated `OPTIONS` preflight returning `200`.
    - [ ] Execute `npm run test:functions` and confirm expected test failures (Red).
- [ ] Task: Implement `requireAuthenticatedUser` in `_shared/auth.ts` and refactor `search-wineries` and `get-winery-details` handlers (TDD Green phase)
    - [ ] Add exported `requireAuthenticatedUser(req, corsHeaders)` to `supabase/functions/_shared/auth.ts` with RFC 6750 case-insensitive Bearer parsing (`/^Bearer\s+([\s\S]+)$/i`), blank-token rejection, `SUPABASE_URL` / key env guard, `try/catch` around `authClient.auth.getUser(token)`, and fail-closed `401` JSON responses with `corsHeaders`.
    - [ ] Refactor `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts` to replace their duplicated inline auth blocks with `requireAuthenticatedUser(req, corsHeaders)` immediately after the `OPTIONS` preflight branch and before request JSON parsing or any downstream API/DB call.
    - [ ] Follow `conductor/code_styleguides/typescript.md` (single quotes, explicit semicolons, no `as` assertions, no `_`-prefixed identifiers).
    - [ ] Execute `npm run test:functions`, `npm run lint`, and `npm run type-check` and confirm all checks pass (Green).
- [ ] Task: Align `supabase/config.ci.toml` with explicit `verify_jwt = true` declarations for `search-wineries` and `get-winery-details` [exempt: infra]
    - [ ] Add explicit `[functions.search-wineries]` (`verify_jwt = true`) and `[functions.get-winery-details]` (`verify_jwt = true`) blocks to `supabase/config.ci.toml` matching `supabase/config.toml`.
    - [ ] Verify configuration parity and run `npm run lint`.
- [ ] Task: Conductor - User Manual Verification 'Phase 1: Edge Function Shared Auth Gate & Config Parity' (Protocol in workflow.md)

## Phase 2: Client `invokeFunction` Token Forwarding, Fail-Fast Guard & Release Notes (Strict TDD)

- [ ] Task: Write failing Jest unit tests for `invokeFunction` session forwarding and unauthenticated fail-fast guard (TDD Red phase)
    - [ ] Create `lib/__tests__/utils/invoke-function.test.ts` mocking `@/utils/supabase/client` (`createClient`).
    - [ ] Add tests asserting that when `supabase.auth.getSession()` returns an active `access_token`, `invokeFunction` explicitly forwards `Authorization: Bearer <access_token>` to `supabase.functions.invoke(...)`.
    - [ ] Add tests asserting that caller-supplied `Authorization` or lowercase `authorization` headers in `options.headers` are preserved without being overwritten.
    - [ ] Add tests asserting that when neither an active session token nor a non-empty caller `Authorization` header exists, `invokeFunction` fails fast without calling `supabase.functions.invoke(...)` and returns `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }`.
    - [ ] Add tests covering offline short-circuit (`navigator.onLine === false`) and WebKit fetch/network error normalization (`isOffline: true`).
    - [ ] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/utils/invoke-function.test.ts` and confirm expected test failures (Red).
- [ ] Task: Harden `invokeFunction` in `lib/utils.ts` with explicit Bearer forwarding and fail-fast 401 guard (TDD Green phase)
    - [ ] Update `invokeFunction` in `lib/utils.ts` to inspect `options?.headers` case-insensitively for a non-empty `Authorization` header before resolving `supabase.auth.getSession()`.
    - [ ] Attach `Authorization: Bearer ${session.access_token}` explicitly when an active session token exists and no caller `Authorization` header was supplied.
    - [ ] Remove the legacy `headers['Authorization'] = ''` workaround and return the structured fail-fast `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }` result when unauthenticated, while preserving offline detection and WebKit error handling.
    - [ ] Execute `./scripts/containers/run-jest-container.sh lib/__tests__/utils/invoke-function.test.ts hooks/__tests__/use-winery-search-edge.test.ts lib/stores/__tests__/wineryStore.test.ts`, `npm run type-check`, and `npm run lint` and confirm all checks pass (Green).
- [ ] Task: Record Issue #134 Edge Function caller auth and client forwarding hardening in `CHANGELOG.md` [exempt: docs]
    - [ ] Add a concise, past-tense bullet under `## [Unreleased]` → `### Security` in `CHANGELOG.md` citing `[#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)` per Keep a Changelog standards in `AGENTS.md`.
    - [ ] Verify documentation diff with `git diff --name-only`.
- [ ] Task: Conductor - User Manual Verification 'Phase 2: Client Token Forwarding, Fail-Fast Guard & Release Notes' (Protocol in workflow.md)
