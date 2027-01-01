# Specification: Harden Edge Function Caller Authentication and Client Token Forwarding for `search-wineries` and `get-winery-details`

**Tracking:** Issue [#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)  
**Architecture Decision:** [ADR-0016](../../../docs/adr/0016-edge-function-caller-auth-and-token-forwarding.md)  
**Domain Context:** [GLOSSARY.md](../../../GLOSSARY.md)  
**Type:** Security & Bug Fix  

## 1. Overview
Baseline JWT verification (`verify_jwt = true` in `supabase/config.toml` and inline `auth.getUser()` checks) for `search-wineries` and `get-winery-details` was introduced during Issue #93 (PR #148, `375cea1f`). A security audit against Issue #134 identified four residual hardening and verification gaps that remain open:

1. **Duplicated & Brittle Edge Auth Gate:** Both `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts` duplicate a 28-line inline auth check that uses a case-sensitive `authHeader.startsWith('Bearer ')` check (contradicting RFC 6750 and the `/^Bearer\s+/i` strip on the following line), executes `createClient(...)` / `authClient.auth.getUser(token)` outside `try/catch` (allowing missing configuration or auth network errors to throw unhandled HTTP `500` errors without CORS headers), uses unpinned `"npm:@supabase/supabase-js@2"` imports instead of the `deno.json` `"@supabase/supabase-js"` mapping, and omits stateless GoTrue client options.
2. **Client `invokeFunction` Forwarding, Normalization & Unauthenticated Guard (`lib/utils.ts`):** `invokeFunction` currently sets `headers['Authorization'] = ''` when no session exists and still dispatches a doomed network call to the Edge Function, relies implicitly on SDK header attachment when a session exists (without case-insensitive override/blank-header handling), leaves `supabase.auth.getSession()` outside `try/catch`, does not normalize server-returned HTTP `401` errors to `isUnauthorized: true`, and lacks dedicated unit test coverage.
3. **Incomplete Downstream-Isolation & Edge-Case Assertions:** Existing tests in `supabase/functions/tests/security-privacy.test.ts` check `401` status codes for missing and invalid tokens, but do not verify zero calls to external Google Places / Gemini APIs, zero database write RPCs, or zero `EdgeRuntime.waitUntil` background tasks on rejection, nor cover malformed/blank `Bearer   `, embedded-whitespace tokens, non-Bearer schemes (`Basic`), case-insensitive `bearer` tokens, CORS headers on every error response, missing Supabase env vars (`500`), or GoTrue outages/thrown auth errors (`503`).
4. **Configuration & Documentation Parity:** `supabase/config.ci.toml` omits explicit `[functions.search-wineries]` and `[functions.get-winery-details]` `verify_jwt = true` blocks (relying on implicit CLI defaults), `docs/adr/` lacked an ADR for the two-tier Edge Function auth policy (now codified in ADR-0016), and `CHANGELOG.md` does not cross-reference `#134` or `ADR-0016`.

## 2. Architectural & Security Invariants
- **Strict User-JWT Fail-Closed Authentication (ADR-0016):** Both `search-wineries` and `get-winery-details` must delegate caller verification to a single shared helper (`requireAuthenticatedUser`) in `supabase/functions/_shared/auth.ts`. `requireAuthenticatedUser` strictly validates end-user JWTs via `auth.getUser(token)` (requiring a non-empty `user.id`) and **never** accepts `SUPABASE_SERVICE_ROLE_KEY` or webhook secrets as an admin bypass.
- **Differentiated Fail-Closed Error Statuses with Full CORS:** Every failure path in `requireAuthenticatedUser` must fail closed with JSON `{ error: '...' }` and full `corsHeaders`:
  - `401 Unauthorized` — missing/malformed `Authorization` header, non-Bearer scheme, blank token, embedded whitespace/CR/LF in token, invalid/expired/revoked JWT, or missing `user.id`.
  - `500 Internal Server Error` — missing or blank `SUPABASE_URL`, or both `SUPABASE_ANON_KEY` and `SUPABASE_SERVICE_ROLE_KEY` missing/blank (log diagnostic via `console.error` without leaking env names/secrets in the response body).
  - `503 Service Unavailable` — `createClient` / `authClient.auth.getUser(token)` throws an exception, or returns an auth infrastructure/retryable error (`AuthRetryableFetchError`, `status === 0`, `status === 429`, or `status >= 500`) (log diagnostic via `console.error`).
- **RFC 6750 Scheme & Token Hygiene:** `Authorization` header parsing must be case-insensitive on the scheme and forbid embedded whitespace/control characters using `/^\s*Bearer\s+(\S+)\s*$/i`.
- **Zero Downstream Execution on Rejection:** When caller authentication fails (`401`, `500`, or `503`), handlers must return immediately before reading request JSON or invoking `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, `/rpc/bulk_upsert_wineries`, or scheduling any `EdgeRuntime.waitUntil` background task.
- **CORS Preflight Preservation:** `OPTIONS` preflight requests must continue returning HTTP `200` with `corsHeaders` (including `authorization` and `x-skip-sw-interception`) prior to any auth gate.
- **Unified Deno SDK Import & Stateless Auth Client:** `supabase/functions/_shared/auth.ts`, `supabase/functions/search-wineries/index.ts`, and `supabase/functions/get-winery-details/index.ts` must import `@supabase/supabase-js` via the `supabase/functions/deno.json` import map (`'@supabase/supabase-js'`), and `requireAuthenticatedUser` must instantiate the auth client with `{ auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false } }`.
- **Explicit Client Token Forwarding, Unauthenticated Short-Circuit & Unified `401` Contract:** `invokeFunction` in `lib/utils.ts` must:
  - Preserve any non-empty caller-supplied `Authorization` header case-insensitively under its single key without duplicating or overwriting it.
  - Strip blank/whitespace-only caller `Authorization` headers (any case) and fall back to the active session's trimmed `access_token`.
  - Explicitly forward `Authorization: Bearer ${accessToken}` when an active session token exists.
  - Handle `getSession()` errors deterministically: network/fetch exceptions map to `isOffline: true`; auth errors or missing/blank tokens fail fast client-side with `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }` without calling `supabase.functions.invoke(...)`.
  - Normalize server-returned HTTP `401` responses from `supabase.functions.invoke(...)` to `{ data: null, error: { ..., status: 401, isUnauthorized: true } }`.
- **TypeScript Style Guardrails:** Follow `conductor/code_styleguides/typescript.md` (avoid `as` type assertions and `any`, avoid `_`-prefixed identifiers, use single quotes and explicit semicolons).

## 3. Functional Requirements

### 3.1 Shared Fail-Closed Edge JWT Helper (`supabase/functions/_shared/auth.ts`)
- Import `createClient` and `type User` from `'@supabase/supabase-js'` (matching `supabase/functions/deno.json` and `send-social-notification/index.ts`).
- Add an exported helper `requireAuthenticatedUser(req: Request, corsHeaders: Record<string, string>)` returning a discriminated union (`{ user: User; response?: undefined } | { user?: undefined; response: Response }`):
  - Extract `Authorization` header; match `/^\s*Bearer\s+(\S+)\s*$/i`. If missing, non-Bearer, blank, or containing embedded whitespace/newlines, return HTTP `401` JSON `{ error: 'Unauthorized: Missing or malformed authorization header' }` with `corsHeaders`.
  - Read trimmed env vars:
    - `supabaseUrl = Deno.env.get('SUPABASE_URL')?.trim() || ''`
    - `supabaseKey = Deno.env.get('SUPABASE_ANON_KEY')?.trim() || Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')?.trim() || ''` (ensuring an empty `SUPABASE_ANON_KEY=""` falls back cleanly to `SUPABASE_SERVICE_ROLE_KEY`).
    - If `!supabaseUrl || !supabaseKey`, log via `console.error` and return HTTP `500` JSON `{ error: 'Server configuration error' }` with `corsHeaders`.
  - Inside `try/catch`:
    - Instantiate a stateless Supabase auth client:
      ```ts
      const authClient = createClient(supabaseUrl, supabaseKey, {
        auth: {
          persistSession: false,
          autoRefreshToken: false,
          detectSessionInUrl: false,
        },
        global: {
          headers: { Authorization: `Bearer ${token}` },
        },
      });
      ```
    - Invoke `const { data, error: authError } = await authClient.auth.getUser(token);`.
    - If `authError` is present:
      - Classify infrastructure/transient outages (`authError.name === 'AuthRetryableFetchError'`, `authError.status === 0`, `authError.status === 429`, or `typeof authError.status === 'number' && authError.status >= 500`): log via `console.error` and return HTTP `503` JSON `{ error: 'Authentication service unavailable' }` with `corsHeaders`.
      - Otherwise (invalid/expired/revoked token): return HTTP `401` JSON `{ error: 'Unauthorized: Invalid or expired token' }` with `corsHeaders`.
    - If `!data?.user?.id`: return HTTP `401` JSON `{ error: 'Unauthorized: Invalid or expired token' }` with `corsHeaders`.
    - On success, return `{ user: data.user }`.
  - In `catch (err: unknown)`: log via `console.error` and return HTTP `503` JSON `{ error: 'Authentication service unavailable' }` with `corsHeaders`.

### 3.2 Refactor `search-wineries` and `get-winery-details` Handlers
- In `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts`:
  - Standardize `createClient` import to `'@supabase/supabase-js'` (matching `supabase/functions/deno.json`).
  - Keep the `OPTIONS` preflight check first (`200` with `corsHeaders`).
  - Replace the duplicated 28-line inline auth block with:
    ```ts
    const authResult = await requireAuthenticatedUser(req, corsHeaders);
    if (authResult.response) {
      return authResult.response;
    }
    ```
  - Ensure no body parsing, Google Places fetch, Gemini fetch, Supabase service-role DB call, or `EdgeRuntime.waitUntil` scheduling runs before `requireAuthenticatedUser` succeeds.

### 3.3 Harden Client `invokeFunction` (`lib/utils.ts`)
- Preserve immediate offline short-circuiting (`typeof window !== 'undefined' && !navigator.onLine` -> `{ data: null, error: { message: 'offline', isOffline: true } }`).
- Inspect `options?.headers` case-insensitively for `authorization`:
  - Build a cloned `headers` object without mutating `options.headers`.
  - If any caller key matching `/^authorization$/i` has a non-empty value after `.trim()`: preserve that single header entry (removing any empty duplicate casing keys) without overwriting it, and proceed directly to `supabase.functions.invoke(...)`.
  - If caller key(s) matching `/^authorization$/i` are empty/whitespace-only: delete all such blank keys from `headers` and fall through to session lookup.
- When no non-empty caller `Authorization` header is present:
  - Wrap `supabase.auth.getSession()` in `try/catch` (guarding against missing `supabase.auth`):
    - If `getSession()` throws: classify network/fetch/offline errors (same offline predicate as invoke) and return `{ data: null, error: { message, originalError: err, isOffline: true } }`; for non-network exceptions, fail closed with the structured `401` unauthorized error below.
    - If `sessionError` is returned or `session?.access_token?.trim()` is missing/empty, return early without calling `supabase.functions.invoke(...)`:
      ```ts
      return {
        data: null,
        error: {
          message: 'Unauthorized: Authentication required',
          status: 401,
          isUnauthorized: true,
        },
      };
      ```
    - Otherwise, set ``headers['Authorization'] = `Bearer ${accessToken}` ``.
- Remove the legacy `headers['Authorization'] = ''` assignment that sent blank auth headers over the wire.
- After `supabase.functions.invoke(functionName, { ...options, headers })`:
  - Preserve WebKit fetch/network error normalization (`isOffline: true`).
  - Normalize server-returned HTTP `401` errors (e.g., `FunctionsHttpError` where `response.error.context?.status === 401` or `response.error.status === 401`) to include `status: 401`, `isUnauthorized: true`, and `message` (explicitly preserving `message` and `name` since object spread does not copy non-enumerable `Error` properties).

### 3.4 Supabase CI Configuration Parity
- Keep `[edge_runtime] enabled = false` in `supabase/config.ci.toml` for CI speed (live post-deploy Edge Function smoke verification is tracked separately in [#157](https://github.com/jarredb9/finger-lakes-app-57/issues/157)), and explicitly add:
  ```toml
  [functions.search-wineries]
  verify_jwt = true

  [functions.get-winery-details]
  verify_jwt = true
  ```
  matching `supabase/config.toml`.

### 3.5 Automated Test Coverage
- **Deno Shared Auth Unit Tests (`supabase/functions/_shared/auth.test.ts` — extend existing file):**
  - Preserve existing `constantTimeEqual` and `verifyBearerSecret` tests.
  - Add unit tests for `requireAuthenticatedUser`:
    - Accepts valid `Bearer <token>`, lowercase `bearer <token>`, and surrounding whitespace (`"  bearer  valid-token  "`).
    - Returns `401` + `corsHeaders` for missing header, `Bearer`, `Bearer   `, `Basic ...`, embedded whitespace (`Bearer tok1 tok2`), embedded newline (`Bearer tok1\ntok2`), invalid/expired token (`401` from `/auth/v1/user`), and response with missing `user.id`.
    - Returns `500` + `corsHeaders` (without leaking env var names) when `SUPABASE_URL` is missing/blank or both `SUPABASE_ANON_KEY` and `SUPABASE_SERVICE_ROLE_KEY` are missing/blank.
    - Falls back cleanly to `SUPABASE_SERVICE_ROLE_KEY` when `SUPABASE_ANON_KEY` is empty (`""`) or whitespace (`"   "`).
    - Returns `503` + `corsHeaders` when `/auth/v1/user` responds with `500` or `429`, or when `fetch` throws a network error.
- **Deno Edge Function Security Regression Tests (`supabase/functions/tests/security-privacy.test.ts`):**
  - Expand `search-wineries` and `get-winery-details` auth tests to assert **zero calls** to `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, and `/rpc/bulk_upsert_wineries`—and **zero `EdgeRuntime.waitUntil` tasks scheduled** on `get-winery-details`—across every `401`, `500`, and `503` rejection path.
  - Verify `401`, `500`, and `503` responses include `Access-Control-Allow-Origin` and `Access-Control-Allow-Headers` (including `x-skip-sw-interception`).
  - Verify blank `Bearer   `, embedded-whitespace `Bearer tok1 tok2`, `Basic ...`, lowercase `bearer <valid-token>` acceptance, missing Supabase env vars (`500`), and thrown/5xx `/auth/v1/user` fail-closed `503`.
  - Verify `OPTIONS` preflight still succeeds with `200` without an `Authorization` header.
- **Jest Client Unit Tests (`lib/__tests__/utils/invoke-function.test.ts`):**
  - Verify `invokeFunction` attaches `Authorization: Bearer <access_token>` from `supabase.auth.getSession()` when invoking `search-wineries` / `get-winery-details`.
  - Verify non-empty caller-provided `Authorization` or lowercase `authorization` headers are preserved under a single key without overwriting or duplicating.
  - Verify blank/whitespace caller `authorization: '   '` is stripped and falls back to `session.access_token` (or fails fast with `401` when unauthenticated).
  - Verify `invokeFunction` fails fast with `{ data: null, error: { message: 'Unauthorized: Authentication required', status: 401, isUnauthorized: true } }` and does NOT call `supabase.functions.invoke` when no session exists, `session.access_token` is blank, `supabase.auth` is absent, or `getSession()` returns an auth error / throws a non-network error.
  - Verify `getSession()` throwing a network/fetch error returns `{ data: null, error: { ..., isOffline: true } }` without invoking the function.
  - Verify server-returned HTTP `401` (`FunctionsHttpError` with `context: { status: 401 }`) is normalized to `{ data: null, error: { ..., status: 401, isUnauthorized: true } }`.
  - Verify offline short-circuit (`navigator.onLine === false`) and WebKit fetch/network error handling remain intact.
- **Regression Suite Verification:**
  - Verify `hooks/__tests__/use-winery-search.test.ts` (which calls the real unmocked `invokeFunction`), `hooks/__tests__/use-winery-search-edge.test.ts`, and `lib/stores/__tests__/wineryStore.test.ts` pass cleanly.

### 3.6 Documentation & Changelog Updates
- Keep [ADR-0016](../../../docs/adr/0016-edge-function-caller-auth-and-token-forwarding.md) aligned with the implemented authentication contract (no `GLOSSARY.md` additions required).
- Add/update the Security bullet under `## [Unreleased]` in `CHANGELOG.md` citing `[#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)` and `[ADR-0016](docs/adr/0016-edge-function-caller-auth-and-token-forwarding.md)` per Keep a Changelog standards in `AGENTS.md`.

## 4. Non-Functional Requirements
- All Deno Edge Function tests (`npm run test:functions`) must pass cleanly without live network access or leaked timers/resources.
- Containerized Jest unit tests (`./scripts/containers/run-jest-container.sh`), ESLint (`npm run lint`), and TypeScript type-checking (`npm run type-check`) must pass with zero errors.
- No regressions in existing callers (`hooks/use-winery-search.ts`, `lib/stores/wineryStore.ts`, or E2E suites).

## 5. Acceptance Criteria
- [ ] `supabase/functions/_shared/auth.ts` exports `requireAuthenticatedUser`, and both `search-wineries` and `get-winery-details` delegate caller authentication to it using unified `'@supabase/supabase-js'` imports and stateless GoTrue options.
- [ ] Missing, malformed, non-Bearer, blank-Bearer, embedded-whitespace, invalid/expired, or missing-`user.id` requests fail closed with HTTP `401` + `corsHeaders`; missing server Supabase env vars fail closed with HTTP `500` + `corsHeaders`; GoTrue `5xx`/`429`/thrown fetch errors fail closed with HTTP `503` + `corsHeaders`—all with zero calls to Google Places, Gemini, DB writes, or `EdgeRuntime.waitUntil` tasks.
- [ ] Case-insensitive `bearer <valid-token>` succeeds, empty `SUPABASE_ANON_KEY=""` falls back to `SUPABASE_SERVICE_ROLE_KEY`, and `OPTIONS` preflight returns `200` with `corsHeaders`.
- [ ] `invokeFunction` in `lib/utils.ts` explicitly forwards `Bearer ${accessToken}` when authenticated, preserves non-empty caller `Authorization` headers case-insensitively without duplication, strips blank caller overrides, handles `getSession()` errors safely, fails fast with `{ status: 401, isUnauthorized: true }` when unauthenticated, and normalizes server-returned HTTP `401` responses to `isUnauthorized: true`.
- [ ] `supabase/config.toml` and `supabase/config.ci.toml` both explicitly configure `verify_jwt = true` for `search-wineries` and `get-winery-details`.
- [ ] `npm run test:functions`, `./scripts/containers/run-jest-container.sh`, `npm run lint`, and `npm run type-check` all pass.
- [ ] `CHANGELOG.md` records the Issue #134 hardening under `## [Unreleased]` → `### Security` citing `#134` and `ADR-0016`.

## 6. Out of Scope
- Modifying `send-social-notification` authentication (already hardened and closed under Issue #150 / PR #177).
- Updating local CLI seed/enrichment scripts (`scripts/db/populate-wineries.ts` / `npm run db:populate` and `scripts/db/enrich-existing-wineries.ts`) to authenticate as a local dev user before invoking Edge Functions — tracked in [#194](https://github.com/jarredb9/finger-lakes-app-57/issues/194).
- Adding automatic `refreshSession()` retry on server `401` or updating caller UX/error messaging in `hooks/use-winery-search.ts` and `lib/stores/wineryStore.ts` to surface re-auth prompts on `isUnauthorized: true` — tracked in [#195](https://github.com/jarredb9/finger-lakes-app-57/issues/195).
- Enabling `[edge_runtime]` in CI or adding live post-deploy Edge Function smoke assertions in `.github/workflows/ci.yml` — tracked in [#157](https://github.com/jarredb9/finger-lakes-app-57/issues/157).
- Rate limiting or per-user API quota tracking on Edge Functions.
- Modifying database migrations or RLS policies (no DDL changes required).
- Modifying `docs/issues/issue-prioritization-matrix.md` beyond routine board tracking (live status is tracked in GitHub Project #2).
