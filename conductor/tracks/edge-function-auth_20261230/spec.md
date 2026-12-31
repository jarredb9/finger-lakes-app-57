# Specification: Harden Edge Function Caller Authentication and Client Token Forwarding for `search-wineries` and `get-winery-details`

**Tracking:** Issue [#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)  
**Domain Context:** [GLOSSARY.md](../../../GLOSSARY.md)  
**Type:** Security & Bug Fix  

## 1. Overview
Baseline JWT verification (`verify_jwt = true` in `supabase/config.toml` and inline `auth.getUser()` checks) for `search-wineries` and `get-winery-details` was introduced during Issue #93 (PR #148, `375cea1f`). A security audit against Issue #134 identified four residual hardening and verification gaps that remain open:

1. **Duplicated & Brittle Edge Auth Gate:** Both `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts` duplicate a 28-line inline auth check that uses a case-sensitive `authHeader.startsWith('Bearer ')` check (contradicting RFC 6750 and the `/^Bearer\s+/i` strip on the following line) and executes `createClient(...)` / `authClient.auth.getUser(token)` outside `try/catch`—allowing missing configuration or auth network errors to throw unhandled HTTP `500` errors instead of failing closed with `401` and CORS headers.
2. **Client `invokeFunction` Forwarding & Unauthenticated Guard (`lib/utils.ts`):** `invokeFunction` currently sets `headers['Authorization'] = ''` when no session exists and still dispatches a doomed network call to the Edge Function, relies implicitly on SDK header attachment when a session exists (without case-insensitive override checks), and lacks dedicated unit test coverage.
3. **Incomplete Downstream-Isolation & Edge-Case Assertions:** Existing tests in `supabase/functions/tests/security-privacy.test.ts` check `401` status codes for missing and invalid tokens, but do not verify zero calls to external Google Places / Gemini APIs or database write RPCs on rejection, nor cover malformed/blank `Bearer   `, non-Bearer schemes (`Basic`), case-insensitive `bearer` tokens, CORS headers on `401` responses, missing Supabase env vars, or thrown auth client errors.
4. **Configuration & Documentation Parity:** `supabase/config.ci.toml` omits explicit `[functions.search-wineries]` and `[functions.get-winery-details]` `verify_jwt = true` blocks (relying on implicit CLI defaults), and `CHANGELOG.md` does not cross-reference `#134`.

## 2. Architectural & Security Invariants
- **Fail-Closed Caller Authentication:** Both `search-wineries` and `get-winery-details` must delegate JWT verification to a single shared helper (`requireAuthenticatedUser`) in `supabase/functions/_shared/auth.ts`. Missing/malformed headers, non-Bearer schemes, blank tokens, missing `SUPABASE_URL`/API key configuration, invalid/expired tokens, and thrown auth client errors must all fail closed with HTTP `401 Unauthorized`, JSON body `{ error: 'Unauthorized: ...' }`, and full `corsHeaders`.
- **RFC 6750 Scheme Compliance:** `Authorization` header scheme matching must be case-insensitive (`/^Bearer\s+([\s\S]+)$/i`) with whitespace trimming and empty-token rejection.
- **Zero Downstream Execution on Rejection:** When caller authentication fails, handlers must return `401` before reading request JSON or invoking `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, or `/rpc/bulk_upsert_wineries`.
- **CORS Preflight Preservation:** `OPTIONS` preflight requests must continue returning HTTP `200` with `corsHeaders` (including `authorization` and `x-skip-sw-interception`) prior to any auth gate.
- **Explicit Client Token Forwarding & Unauthenticated Short-Circuit:** `invokeFunction` in `lib/utils.ts` must explicitly forward `Authorization: Bearer ${session.access_token}` when a session exists (preserving any caller-supplied `Authorization` header case-insensitively) and must fail fast client-side with a structured `401` error when neither an active session token nor a non-empty caller `Authorization` header is present, without issuing a network request.
- **TypeScript Style Guardrails:** Follow `conductor/code_styleguides/typescript.md` (avoid `as` type assertions, avoid `_`-prefixed identifiers, use single quotes and explicit semicolons).

## 3. Functional Requirements

### 3.1 Shared Fail-Closed Edge JWT Helper (`supabase/functions/_shared/auth.ts`)
- Add an exported helper `requireAuthenticatedUser(req: Request, corsHeaders: Record<string, string>)` returning a discriminated union (e.g., `{ user: User; response?: undefined } | { user?: undefined; response: Response }`):
  - Extract `Authorization` header; match `/^Bearer\s+([\s\S]+)$/i` and trim the token. Return `401` with `corsHeaders` if missing, non-Bearer, or empty after trimming.
  - Read `SUPABASE_URL` and `SUPABASE_ANON_KEY ?? SUPABASE_SERVICE_ROLE_KEY` from `Deno.env`. If either `supabaseUrl` or `supabaseKey` is blank/missing, fail closed with `401` and `corsHeaders`.
  - Instantiate a Supabase auth client scoped with ``{ global: { headers: { Authorization: `Bearer ${token}` } } }`` and invoke `authClient.auth.getUser(token)` inside `try/catch`.
  - If `authError`, `!user`, or a thrown exception occurs, fail closed with HTTP `401` JSON `{ error: 'Unauthorized: Invalid or expired token' }` and `corsHeaders`.
  - On success, return `{ user }`.

### 3.2 Refactor `search-wineries` and `get-winery-details` Handlers
- In `supabase/functions/search-wineries/index.ts` and `supabase/functions/get-winery-details/index.ts`:
  - Keep the `OPTIONS` preflight check first (`200` with `corsHeaders`).
  - Replace the duplicated 28-line auth block with `const authResult = await requireAuthenticatedUser(req, corsHeaders); if (authResult.response) { return authResult.response; }`.
  - Ensure no body parsing, Google Places fetch, Gemini fetch, or Supabase service-role DB call runs before `requireAuthenticatedUser` succeeds.

### 3.3 Harden Client `invokeFunction` (`lib/utils.ts`)
- Inspect `options?.headers` case-insensitively for an existing non-empty `Authorization` header.
- When no caller `Authorization` header is supplied:
  - Call `supabase.auth.getSession()` safely (guarding against missing `supabase.auth` or session errors).
  - If `session?.access_token` is present and non-empty, set ``headers['Authorization'] = `Bearer ${session.access_token}` ``.
  - If no `session?.access_token` is available, return early without calling `supabase.functions.invoke(...)`:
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
- Remove the legacy `headers['Authorization'] = ''` assignment that sent blank auth headers over the wire.
- Preserve existing offline short-circuiting (`navigator.onLine === false`) and WebKit fetch/network error normalization (`isOffline: true`).

### 3.4 Supabase CI Configuration Parity
- In `supabase/config.ci.toml`, explicitly add:
  ```toml
  [functions.search-wineries]
  verify_jwt = true

  [functions.get-winery-details]
  verify_jwt = true
  ```
  matching `supabase/config.toml`.

### 3.5 Automated Test Coverage
- **Deno Shared Auth Unit Tests (`supabase/functions/_shared/auth.test.ts`):**
  - Verify `requireAuthenticatedUser` accepts valid `Bearer <token>` and lowercase `bearer <token>` headers.
  - Verify `401` + `corsHeaders` for missing header, `Bearer`, `Bearer   `, `Basic ...`, missing `SUPABASE_URL` / API keys, invalid/expired token from `/auth/v1/user`, and thrown `fetch` errors.
- **Deno Edge Function Security Regression Tests (`supabase/functions/tests/security-privacy.test.ts`):**
  - Expand `search-wineries` and `get-winery-details` auth tests to assert **zero calls** to `places.googleapis.com`, `generativelanguage.googleapis.com`, `/rest/v1/wineries`, and `/rpc/bulk_upsert_wineries` on every `401` rejection path.
  - Verify `401` responses include `Access-Control-Allow-Origin` and `Access-Control-Allow-Headers` (including `x-skip-sw-interception`).
  - Verify blank `Bearer   `, `Basic ...`, lowercase `bearer <valid-token>` acceptance, and fail-closed `401` when `/auth/v1/user` rejects/throws.
  - Verify `OPTIONS` preflight still succeeds with `200` without an `Authorization` header.
- **Jest Client Unit Tests (`lib/__tests__/utils/invoke-function.test.ts`):**
  - Verify `invokeFunction` attaches `Authorization: Bearer <access_token>` from `supabase.auth.getSession()` when invoking `search-wineries` / `get-winery-details`.
  - Verify caller-provided `Authorization` / `authorization` headers are preserved without overwriting.
  - Verify `invokeFunction` fails fast with `{ data: null, error: { status: 401, isUnauthorized: true, ... } }` and does NOT call `supabase.functions.invoke` when no session and no explicit `Authorization` header exist.
  - Verify offline short-circuit and WebKit network error handling remain intact.

### 3.6 Documentation & Changelog Updates
- Add/update the Security bullet under `## [Unreleased]` in `CHANGELOG.md` citing `[#134](https://github.com/jarredb9/finger-lakes-app-57/issues/134)` per Keep a Changelog standards in `AGENTS.md`.

## 4. Non-Functional Requirements
- All Deno Edge Function tests (`npm run test:functions`) must pass cleanly without live network access.
- Containerized Jest unit tests (`./scripts/containers/run-jest-container.sh`), ESLint (`npm run lint`), and TypeScript type-checking (`npm run type-check`) must pass with zero errors.
- No regressions in existing callers (`hooks/use-winery-search.ts`, `lib/stores/wineryStore.ts`, or E2E suites).

## 5. Acceptance Criteria
- [ ] `supabase/functions/_shared/auth.ts` exports `requireAuthenticatedUser`, and both `search-wineries` and `get-winery-details` delegate caller authentication to it.
- [ ] Unauthenticated, malformed, non-Bearer, blank-Bearer, invalid/expired, misconfigured-env, and auth-throwing requests to `search-wineries` and `get-winery-details` all fail closed with HTTP `401` + `corsHeaders` and zero calls to Google Places, Gemini, or DB writes.
- [ ] Case-insensitive `bearer <valid-token>` succeeds, and `OPTIONS` preflight returns `200` with `corsHeaders`.
- [ ] `invokeFunction` in `lib/utils.ts` explicitly forwards `Bearer ${session.access_token}` when authenticated, preserves caller-supplied `Authorization` headers, and fails fast with a structured `401` error (`isUnauthorized: true`) without invoking the network when unauthenticated.
- [ ] `supabase/config.toml` and `supabase/config.ci.toml` both explicitly configure `verify_jwt = true` for `search-wineries` and `get-winery-details`.
- [ ] `npm run test:functions`, `./scripts/containers/run-jest-container.sh`, `npm run lint`, and `npm run type-check` all pass.
- [ ] `CHANGELOG.md` records the Issue #134 hardening under `## [Unreleased]` → `### Security`.

## 6. Out of Scope
- Modifying `send-social-notification` authentication (already hardened and closed under Issue #150 / PR #177).
- Rate limiting or per-user API quota tracking on Edge Functions.
- Modifying database migrations or RLS policies (no DDL changes required).
- Modifying `docs/issues/issue-prioritization-matrix.md` beyond routine board tracking (live status is tracked in GitHub Project #2).
