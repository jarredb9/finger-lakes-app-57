import { assertEquals } from "std/testing/asserts.ts";
import { stub } from "std/testing/mock.ts";
import { generateGeminiSummary } from "../_shared/gemini.ts";
import { mockDenoEnv } from "../_shared/testing-helpers.ts";

// Stub Deno.serve prior to importing modules to avoid port 8000 collisions from top-level Deno.serve()
const serveStub = stub(Deno, "serve", () => ({ finished: Promise.resolve() } as unknown as ReturnType<typeof Deno.serve>));

const { handler: searchWineriesHandler } = await import("../search-wineries/index.ts");
const { handler: getWineryDetailsHandler } = await import("../get-winery-details/index.ts");
const { handler: sendSocialNotificationHandler } = await import("../send-social-notification/index.ts");

serveStub.restore();

/**
 * Creates a synthetic HTTP Request targeting an Edge Function handler.
 */
export function createMockRequest(
  url: string,
  options: {
    method?: string;
    authHeader?: string | null;
    body?: Record<string, unknown>;
  } = {}
): Request {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (options.authHeader !== undefined && options.authHeader !== null) {
    headers["Authorization"] = options.authHeader;
  }
  return new Request(url, {
    method: options.method || "POST",
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
}

const FORBIDDEN_DOWNSTREAM_SUBSTRINGS = [
  'places.googleapis.com',
  'generativelanguage.googleapis.com',
  '/rest/v1/wineries',
  '/rpc/bulk_upsert_wineries',
];

const MOCK_GOTRUE_USER_ID = '11111111-1111-4111-8111-111111111111';

interface ExactEnvStub {
  restore: () => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function stubExactDenoEnv(vars: Record<string, string | undefined>): ExactEnvStub {
  const envStub = stub(Deno.env, 'get', (key: string) =>
    Object.prototype.hasOwnProperty.call(vars, key) ? vars[key] : undefined
  );
  return {
    restore: () => envStub.restore(),
  };
}

function assertSecurityCorsHeaders(res: Response): void {
  assertEquals(
    res.headers.get('Access-Control-Allow-Origin'),
    '*',
    'Expected Access-Control-Allow-Origin header to be "*"',
  );
  const allowHeaders = (res.headers.get('Access-Control-Allow-Headers') ?? '').toLowerCase();
  assertEquals(
    allowHeaders.includes('authorization'),
    true,
    `Expected Access-Control-Allow-Headers to include "authorization", got "${allowHeaders}"`,
  );
  assertEquals(
    allowHeaders.includes('x-skip-sw-interception'),
    true,
    `Expected Access-Control-Allow-Headers to include "x-skip-sw-interception", got "${allowHeaders}"`,
  );
}

function assertNoDownstreamCalls(calledUrls: string[]): void {
  for (const forbidden of FORBIDDEN_DOWNSTREAM_SUBSTRINGS) {
    assertEquals(
      calledUrls.some((url) => url.includes(forbidden)),
      false,
      `Expected zero downstream calls containing "${forbidden}", got: ${calledUrls.join(', ')}`,
    );
  }
}

function assertJsonErrorMatches(body: unknown, pattern: RegExp, label?: string): void {
  assertEquals(isRecord(body), true, `Expected JSON object response${label ? ` for ${label}` : ''}`);
  const errorValue = isRecord(body) ? body.error : undefined;
  assertEquals(
    typeof errorValue === 'string' && pattern.test(errorValue),
    true,
    `Expected error matching ${pattern}${label ? ` for ${label}` : ''}, got: ${String(errorValue)}`,
  );
}

function extractHeaderFromFetch(
  input: string | URL | Request,
  init: RequestInit | undefined,
  name: string,
): string | null {
  const target = name.toLowerCase();
  if (init?.headers) {
    if (init.headers instanceof Headers) {
      return init.headers.get(target);
    }
    if (Array.isArray(init.headers)) {
      const entry = init.headers.find(([key]) => key.toLowerCase() === target);
      return entry ? entry[1] : null;
    }
    for (const [key, value] of Object.entries(init.headers)) {
      if (key.toLowerCase() === target && typeof value === 'string') {
        return value;
      }
    }
  }
  if (input instanceof Request) {
    return input.headers.get(target);
  }
  return null;
}

function createRawAuthHeaderRequest(
  url: string,
  rawAuthHeader: string,
  body: Record<string, unknown>,
): { req: Request; restore: () => void } {
  const req = createMockRequest(url, { body, authHeader: null });
  const headerStub = stub(req.headers, 'get', (name: string) =>
    name.toLowerCase() === 'authorization' ? rawAuthHeader : null
  );
  return {
    req,
    restore: () => headerStub.restore(),
  };
}

function createMockGoTrueUser(): Record<string, unknown> {
  return {
    id: MOCK_GOTRUE_USER_ID,
    aud: 'authenticated',
    role: 'authenticated',
    email: 'test@example.com',
  };
}

function assertNoEnvLeak(body: unknown, secrets: string[], label: string): void {
  const errorText = isRecord(body) && typeof body.error === 'string' ? body.error : '';
  assertEquals(errorText.trim().length > 0, true, `Expected non-empty error for ${label}`);
  for (const forbidden of [
    'SUPABASE_URL',
    'SUPABASE_ANON_KEY',
    'SUPABASE_SERVICE_ROLE_KEY',
    ...secrets,
  ]) {
    assertEquals(
      errorText.includes(forbidden),
      false,
      `Expected error for ${label} not to leak "${forbidden}"`,
    );
  }
}

// ============================================================================
// 1. search-wineries Bearer Token Authentication Gate
// ============================================================================

Deno.test("search-wineries auth - returns 401 when Authorization header is missing", async () => {
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const fetchStub = stub(
    globalThis,
    "fetch",
    () => Promise.resolve(new Response(JSON.stringify({ places: [] }), { status: 200 }))
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { query: "test winery" },
      authHeader: null,
    });

    const res = await searchWineriesHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(fetchStub.calls.map((c) => c.args[0].toString()));
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("search-wineries auth - returns 401 when Authorization Bearer token is invalid", async () => {
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const calledUrls: string[] = [];
  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      calledUrls.push(urlStr);
      if (urlStr.includes("/auth/v1/user")) {
        return Promise.resolve(
          new Response(JSON.stringify({ message: "Invalid token" }), { status: 401 })
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ places: [] }), { status: 200 }));
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { query: "test winery" },
      authHeader: "Bearer invalid-or-expired-token",
    });

    const res = await searchWineriesHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(calledUrls);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test('search-wineries auth - rejects malformed, blank, non-Bearer, and embedded-whitespace headers with 401 and zero fetch calls', async () => {
  const invalidCases: Array<{ label: string; header: string; raw: boolean }> = [
    { label: 'bare Bearer', header: 'Bearer', raw: false },
    { label: 'blank Bearer', header: 'Bearer   ', raw: false },
    { label: 'Basic scheme', header: 'Basic dXNlcjpwYXNz', raw: false },
    { label: 'embedded space', header: 'Bearer tok1 tok2', raw: false },
    { label: 'embedded newline', header: 'Bearer tok1\ntok2', raw: true },
  ];

  for (const testCase of invalidCases) {
    const envStub = stubExactDenoEnv({
      GOOGLE_MAPS_API_KEY: 'test-key',
      SUPABASE_URL: 'https://test.supabase.co',
      SUPABASE_ANON_KEY: 'test-anon-key',
      SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
    });
    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.reject(new Error(`Unexpected fetch for ${testCase.label}`)),
    );
    const rawReq = testCase.raw
      ? createRawAuthHeaderRequest('https://test.com', testCase.header, { query: 'test winery' })
      : null;
    const req = rawReq
      ? rawReq.req
      : createMockRequest('https://test.com', {
          body: { query: 'test winery' },
          authHeader: testCase.header,
        });

    try {
      const res = await searchWineriesHandler(req);
      assertEquals(res.status, 401, `Expected 401 for ${testCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertJsonErrorMatches(data, /unauthorized/i, testCase.label);
      assertEquals(fetchStub.calls.length, 0, `Expected zero fetch calls for ${testCase.label}`);
    } finally {
      if (rawReq) {
        rawReq.restore();
      }
      fetchStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('search-wineries auth - returns 401 with CORS headers and zero downstream calls when GoTrue 200 omits user.id', async () => {
  const envStub = stubExactDenoEnv({
    GOOGLE_MAPS_API_KEY: 'test-key',
    SUPABASE_URL: 'https://test.supabase.co',
    SUPABASE_ANON_KEY: 'test-anon-key',
    SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
  });
  const calledUrls: string[] = [];
  const fetchStub = stub(
    globalThis,
    'fetch',
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      calledUrls.push(urlStr);
      if (urlStr.includes('/auth/v1/user')) {
        return Promise.resolve(
          new Response(JSON.stringify({ email: 'no-id@example.com' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ places: [] }), { status: 200 }));
    },
  );

  try {
    const req = createMockRequest('https://test.com', {
      body: { query: 'test winery' },
      authHeader: 'Bearer valid-format-token',
    });
    const res = await searchWineriesHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(calledUrls);
  } finally {
    fetchStub.restore();
    envStub.restore();
  }
});

Deno.test('search-wineries auth - accepts lowercase bearer valid token', async () => {
  const envStub = stubExactDenoEnv({
    GOOGLE_MAPS_API_KEY: 'test-key',
    SUPABASE_URL: 'https://test.supabase.co',
    SUPABASE_ANON_KEY: 'test-anon-key',
    SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
  });
  const captured: { authHeader: string | null } = { authHeader: null };
  const fetchStub = stub(
    globalThis,
    'fetch',
    (input: string | URL | Request, init?: RequestInit) => {
      const urlStr = input.toString();
      if (urlStr.includes('/auth/v1/user')) {
        captured.authHeader = extractHeaderFromFetch(input, init, 'authorization');
        return Promise.resolve(
          new Response(JSON.stringify(createMockGoTrueUser()), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (urlStr.includes('places.googleapis.com')) {
        return Promise.resolve(
          new Response(JSON.stringify({ places: [] }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.reject(new Error(`Unexpected fetch to ${urlStr}`));
    },
  );

  try {
    const req = createMockRequest('https://test.com', {
      body: { query: 'test winery' },
      authHeader: 'bearer valid-user-token',
    });
    const res = await searchWineriesHandler(req);
    assertEquals(res.status, 200);
    assertEquals(
      typeof captured.authHeader === 'string' && captured.authHeader.toLowerCase() === 'bearer valid-user-token',
      true,
      `Expected Authorization header matching Bearer valid-user-token, got: ${String(captured.authHeader)}`,
    );
  } finally {
    fetchStub.restore();
    envStub.restore();
  }
});

Deno.test('search-wineries auth - returns 500 with CORS headers and zero downstream calls when Supabase env vars are missing or blank', async () => {
  const envCases: Array<{ label: string; vars: Record<string, string | undefined> }> = [
    {
      label: 'SUPABASE_URL omitted',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_ANON_KEY: 'test-anon-key',
        SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
      },
    },
    {
      label: 'SUPABASE_URL blank',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: '   ',
        SUPABASE_ANON_KEY: 'test-anon-key',
        SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
      },
    },
    {
      label: 'both keys omitted',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: 'https://test.supabase.co',
      },
    },
    {
      label: 'both keys blank',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: 'https://test.supabase.co',
        SUPABASE_ANON_KEY: '',
        SUPABASE_SERVICE_ROLE_KEY: '   ',
      },
    },
  ];

  for (const envCase of envCases) {
    const envStub = stubExactDenoEnv(envCase.vars);
    const consoleErrorStub = stub(console, 'error', () => undefined);
    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.reject(new Error(`Unexpected fetch for ${envCase.label}`)),
    );

    try {
      const req = createMockRequest('https://test.com', {
        body: { query: 'test winery' },
        authHeader: 'Bearer valid-user-token',
      });
      const res = await searchWineriesHandler(req);
      assertEquals(res.status, 500, `Expected 500 for ${envCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertNoEnvLeak(data, ['test-anon-key', 'test-role-key', 'https://test.supabase.co'], envCase.label);
      assertEquals(fetchStub.calls.length, 0, `Expected zero fetch calls for ${envCase.label}`);
    } finally {
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('search-wineries auth - fails closed with 503 and zero downstream calls on GoTrue 500, 429, or fetch error', async () => {
  const failureCases: Array<{ label: string; handler: () => Promise<Response> }> = [
    {
      label: 'GoTrue 500',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'Internal error' }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    },
    {
      label: 'GoTrue 429',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'Rate limited' }), {
          status: 429,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    },
    {
      label: 'fetch network error',
      handler: () => Promise.reject(new TypeError('Failed to fetch')),
    },
  ];

  for (const failureCase of failureCases) {
    const envStub = stubExactDenoEnv({
      GOOGLE_MAPS_API_KEY: 'test-key',
      SUPABASE_URL: 'https://test.supabase.co',
      SUPABASE_ANON_KEY: 'test-anon-key',
      SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
    });
    const consoleErrorStub = stub(console, 'error', () => undefined);
    const calledUrls: string[] = [];
    const fetchStub = stub(
      globalThis,
      'fetch',
      (input: string | URL | Request) => {
        const urlStr = input.toString();
        calledUrls.push(urlStr);
        if (urlStr.includes('/auth/v1/user')) {
          return failureCase.handler();
        }
        return Promise.resolve(new Response(JSON.stringify({ places: [] }), { status: 200 }));
      },
    );

    try {
      const req = createMockRequest('https://test.com', {
        body: { query: 'test winery' },
        authHeader: 'Bearer valid-user-token',
      });
      const res = await searchWineriesHandler(req);
      assertEquals(res.status, 503, `Expected 503 for ${failureCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertJsonErrorMatches(data, /unavailable/i, failureCase.label);
      assertNoDownstreamCalls(calledUrls);
    } finally {
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('search-wineries auth - allows unauthenticated OPTIONS preflight with 200 and CORS headers', async () => {
  const envStub = stubExactDenoEnv({});
  const fetchStub = stub(
    globalThis,
    'fetch',
    () => Promise.reject(new Error('Unexpected fetch on OPTIONS preflight')),
  );

  try {
    const req = createMockRequest('https://test.com', {
      method: 'OPTIONS',
      authHeader: null,
    });
    const res = await searchWineriesHandler(req);
    assertEquals(res.status, 200);
    assertSecurityCorsHeaders(res);
    assertEquals(fetchStub.calls.length, 0);
  } finally {
    fetchStub.restore();
    envStub.restore();
  }
});

// ============================================================================
// 2. get-winery-details Bearer Token Authentication Gate
// ============================================================================

Deno.test("get-winery-details auth - returns 401 when Authorization header is missing", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const calledUrls: string[] = [];
  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      calledUrls.push(url.toString());
      return Promise.resolve(
        new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest", enrichment_tier: "enriched" }), { status: 200 })
      );
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { placeId: "ChIJtest" },
      authHeader: null,
    });

    const res = await getWineryDetailsHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(calledUrls);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details auth - returns 401 when Authorization Bearer token is invalid", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const calledUrls: string[] = [];
  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      calledUrls.push(urlStr);
      if (urlStr.includes("/auth/v1/user")) {
        return Promise.resolve(
          new Response(JSON.stringify({ message: "Invalid token" }), { status: 401 })
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest", enrichment_tier: "enriched" }), { status: 200 })
      );
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { placeId: "ChIJtest" },
      authHeader: "Bearer invalid-or-expired-token",
    });

    const res = await getWineryDetailsHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(calledUrls);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test('get-winery-details auth - rejects malformed, blank, non-Bearer, and embedded-whitespace headers with 401 and zero fetch or background tasks', async () => {
  const invalidCases: Array<{ label: string; header: string; raw: boolean }> = [
    { label: 'bare Bearer', header: 'Bearer', raw: false },
    { label: 'blank Bearer', header: 'Bearer   ', raw: false },
    { label: 'Basic scheme', header: 'Basic dXNlcjpwYXNz', raw: false },
    { label: 'embedded space', header: 'Bearer tok1 tok2', raw: false },
    { label: 'embedded newline', header: 'Bearer tok1\ntok2', raw: true },
  ];

  for (const testCase of invalidCases) {
    const edgeRuntime = installEdgeRuntimeStub();
    const envStub = stubExactDenoEnv({
      GOOGLE_MAPS_API_KEY: 'test-key',
      SUPABASE_URL: 'https://test.supabase.co',
      SUPABASE_ANON_KEY: 'test-anon-key',
      SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
    });
    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.reject(new Error(`Unexpected fetch for ${testCase.label}`)),
    );
    const rawReq = testCase.raw
      ? createRawAuthHeaderRequest('https://test.com', testCase.header, { placeId: 'ChIJtest' })
      : null;
    const req = rawReq
      ? rawReq.req
      : createMockRequest('https://test.com', {
          body: { placeId: 'ChIJtest' },
          authHeader: testCase.header,
        });

    try {
      const res = await getWineryDetailsHandler(req);
      assertEquals(res.status, 401, `Expected 401 for ${testCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertJsonErrorMatches(data, /unauthorized/i, testCase.label);
      assertEquals(fetchStub.calls.length, 0, `Expected zero fetch calls for ${testCase.label}`);
      assertEquals(edgeRuntime.pendingTasks.length, 0, `Expected zero background tasks for ${testCase.label}`);
    } finally {
      if (rawReq) {
        rawReq.restore();
      }
      await Promise.allSettled(edgeRuntime.pendingTasks);
      edgeRuntime.restore();
      fetchStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('get-winery-details auth - returns 401 with CORS headers and zero downstream or background tasks when GoTrue 200 omits user.id', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = stubExactDenoEnv({
    GOOGLE_MAPS_API_KEY: 'test-key',
    SUPABASE_URL: 'https://test.supabase.co',
    SUPABASE_ANON_KEY: 'test-anon-key',
    SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
  });
  const calledUrls: string[] = [];
  const fetchStub = stub(
    globalThis,
    'fetch',
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      calledUrls.push(urlStr);
      if (urlStr.includes('/auth/v1/user')) {
        return Promise.resolve(
          new Response(JSON.stringify({ email: 'no-id@example.com' }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ id: 123, google_place_id: 'ChIJtest', enrichment_tier: 'enriched' }), {
          status: 200,
        }),
      );
    },
  );

  try {
    const req = createMockRequest('https://test.com', {
      body: { placeId: 'ChIJtest' },
      authHeader: 'Bearer valid-format-token',
    });
    const res = await getWineryDetailsHandler(req);
    assertEquals(res.status, 401);
    assertSecurityCorsHeaders(res);
    const data: unknown = await res.json();
    assertJsonErrorMatches(data, /unauthorized/i);
    assertNoDownstreamCalls(calledUrls);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    fetchStub.restore();
    envStub.restore();
  }
});

Deno.test('get-winery-details auth - accepts lowercase bearer valid token', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = stubExactDenoEnv({
    GOOGLE_MAPS_API_KEY: 'test-key',
    SUPABASE_URL: 'https://test.supabase.co',
    SUPABASE_ANON_KEY: 'test-anon-key',
    SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
  });
  const captured: { authHeader: string | null } = { authHeader: null };
  const fetchStub = stub(
    globalThis,
    'fetch',
    (input: string | URL | Request, init?: RequestInit) => {
      const urlStr = input.toString();
      if (urlStr.includes('/auth/v1/user')) {
        captured.authHeader = extractHeaderFromFetch(input, init, 'authorization');
        return Promise.resolve(
          new Response(JSON.stringify(createMockGoTrueUser()), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (urlStr.includes('/rest/v1/wineries')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 123,
              google_place_id: 'ChIJtest',
              enrichment_tier: 'enriched',
              generative_summary: { overview: { text: 'Fresh summary' } },
              last_enriched_at: new Date().toISOString(),
            }),
            {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            },
          ),
        );
      }
      return Promise.reject(new Error(`Unexpected fetch to ${urlStr}`));
    },
  );

  try {
    const req = createMockRequest('https://test.com', {
      body: { placeId: 'ChIJtest' },
      authHeader: 'bearer valid-user-token',
    });
    const res = await getWineryDetailsHandler(req);
    assertEquals(res.status, 200);
    assertEquals(
      typeof captured.authHeader === 'string' && captured.authHeader.toLowerCase() === 'bearer valid-user-token',
      true,
      `Expected Authorization header matching Bearer valid-user-token, got: ${String(captured.authHeader)}`,
    );
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    fetchStub.restore();
    envStub.restore();
  }
});

Deno.test('get-winery-details auth - returns 500 with CORS headers and zero downstream or background tasks when Supabase env vars are missing or blank', async () => {
  const envCases: Array<{ label: string; vars: Record<string, string | undefined> }> = [
    {
      label: 'SUPABASE_URL omitted',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_ANON_KEY: 'test-anon-key',
        SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
      },
    },
    {
      label: 'SUPABASE_URL blank',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: '   ',
        SUPABASE_ANON_KEY: 'test-anon-key',
        SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
      },
    },
    {
      label: 'both keys omitted',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: 'https://test.supabase.co',
      },
    },
    {
      label: 'both keys blank',
      vars: {
        GOOGLE_MAPS_API_KEY: 'test-key',
        SUPABASE_URL: 'https://test.supabase.co',
        SUPABASE_ANON_KEY: '',
        SUPABASE_SERVICE_ROLE_KEY: '   ',
      },
    },
  ];

  for (const envCase of envCases) {
    const edgeRuntime = installEdgeRuntimeStub();
    const envStub = stubExactDenoEnv(envCase.vars);
    const consoleErrorStub = stub(console, 'error', () => undefined);
    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.reject(new Error(`Unexpected fetch for ${envCase.label}`)),
    );

    try {
      const req = createMockRequest('https://test.com', {
        body: { placeId: 'ChIJtest' },
        authHeader: 'Bearer valid-user-token',
      });
      const res = await getWineryDetailsHandler(req);
      assertEquals(res.status, 500, `Expected 500 for ${envCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertNoEnvLeak(data, ['test-anon-key', 'test-role-key', 'https://test.supabase.co'], envCase.label);
      assertEquals(fetchStub.calls.length, 0, `Expected zero fetch calls for ${envCase.label}`);
      assertEquals(edgeRuntime.pendingTasks.length, 0, `Expected zero background tasks for ${envCase.label}`);
    } finally {
      await Promise.allSettled(edgeRuntime.pendingTasks);
      edgeRuntime.restore();
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('get-winery-details auth - fails closed with 503 and zero downstream or background tasks on GoTrue 500, 429, or fetch error', async () => {
  const failureCases: Array<{ label: string; handler: () => Promise<Response> }> = [
    {
      label: 'GoTrue 500',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'Internal error' }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    },
    {
      label: 'GoTrue 429',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'Rate limited' }), {
          status: 429,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    },
    {
      label: 'fetch network error',
      handler: () => Promise.reject(new TypeError('Failed to fetch')),
    },
  ];

  for (const failureCase of failureCases) {
    const edgeRuntime = installEdgeRuntimeStub();
    const envStub = stubExactDenoEnv({
      GOOGLE_MAPS_API_KEY: 'test-key',
      SUPABASE_URL: 'https://test.supabase.co',
      SUPABASE_ANON_KEY: 'test-anon-key',
      SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
    });
    const consoleErrorStub = stub(console, 'error', () => undefined);
    const calledUrls: string[] = [];
    const fetchStub = stub(
      globalThis,
      'fetch',
      (input: string | URL | Request) => {
        const urlStr = input.toString();
        calledUrls.push(urlStr);
        if (urlStr.includes('/auth/v1/user')) {
          return failureCase.handler();
        }
        return Promise.resolve(
          new Response(JSON.stringify({ id: 123, google_place_id: 'ChIJtest', enrichment_tier: 'enriched' }), {
            status: 200,
          }),
        );
      },
    );

    try {
      const req = createMockRequest('https://test.com', {
        body: { placeId: 'ChIJtest' },
        authHeader: 'Bearer valid-user-token',
      });
      const res = await getWineryDetailsHandler(req);
      assertEquals(res.status, 503, `Expected 503 for ${failureCase.label}`);
      assertSecurityCorsHeaders(res);
      const data: unknown = await res.json();
      assertJsonErrorMatches(data, /unavailable/i, failureCase.label);
      assertNoDownstreamCalls(calledUrls);
      assertEquals(edgeRuntime.pendingTasks.length, 0, `Expected zero background tasks for ${failureCase.label}`);
    } finally {
      await Promise.allSettled(edgeRuntime.pendingTasks);
      edgeRuntime.restore();
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('get-winery-details auth - allows unauthenticated OPTIONS preflight with 200 and CORS headers', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = stubExactDenoEnv({});
  const fetchStub = stub(
    globalThis,
    'fetch',
    () => Promise.reject(new Error('Unexpected fetch on OPTIONS preflight')),
  );

  try {
    const req = createMockRequest('https://test.com', {
      method: 'OPTIONS',
      authHeader: null,
    });
    const res = await getWineryDetailsHandler(req);
    assertEquals(res.status, 200);
    assertSecurityCorsHeaders(res);
    assertEquals(fetchStub.calls.length, 0);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    fetchStub.restore();
    envStub.restore();
  }
});

interface EdgeRuntimeMock {
  waitUntil: (promise: Promise<unknown>) => void;
}

interface EdgeRuntimeHarness {
  pendingTasks: Promise<unknown>[];
  flush: () => Promise<void>;
  restore: () => void;
}

function installEdgeRuntimeStub(): EdgeRuntimeHarness {
  const originalDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'EdgeRuntime');
  const pendingTasks: Promise<unknown>[] = [];
  const mockRuntime: EdgeRuntimeMock = {
    waitUntil(promise: Promise<unknown>) {
      pendingTasks.push(Promise.resolve(promise));
    },
  };

  Object.defineProperty(globalThis, 'EdgeRuntime', {
    value: mockRuntime,
    configurable: true,
    writable: true,
  });

  return {
    pendingTasks,
    async flush() {
      while (pendingTasks.length > 0) {
        const batch = pendingTasks.splice(0, pendingTasks.length);
        await Promise.all(batch);
      }
    },
    restore() {
      if (originalDescriptor) {
        Object.defineProperty(globalThis, 'EdgeRuntime', originalDescriptor);
      } else {
        Reflect.deleteProperty(globalThis, 'EdgeRuntime');
      }
    },
  };
}

// ============================================================================
// 3. get-winery-details Private Review Isolation & AI Opt-In Consent Guard
// ============================================================================

Deno.test("get-winery-details privacy - filters is_private=eq.false and checks ai_enabled at database seam", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  let capturedVisitsUrl = "";

  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes("/rest/v1/wineries")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest", enrichment_tier: "basic" }), { status: 200 })
        );
      }
      if (urlStr.includes("places.googleapis.com")) {
        return Promise.resolve(
          new Response(JSON.stringify({
            id: "ChIJtest",
            displayName: { text: "Test Winery" },
            formattedAddress: "123 Main St",
            location: { latitude: 42.1, longitude: -76.1 },
          }), { status: 200 })
        );
      }
      if (urlStr.includes("/rest/v1/visits")) {
        capturedVisitsUrl = urlStr;
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      if (urlStr.includes("/rpc/bulk_upsert_wineries")) {
        return Promise.resolve(new Response(JSON.stringify(null), { status: 200 }));
      }
      if (urlStr.includes("generativelanguage.googleapis.com")) {
        return Promise.resolve(
          new Response(JSON.stringify({
            candidates: [{ content: { parts: [{ text: JSON.stringify({ summary: "Summary" }) }] } }]
          }), { status: 200 })
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest" }), { status: 200 }));
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { placeId: "ChIJtest" },
      authHeader: "Bearer valid-user-token",
    });

    await getWineryDetailsHandler(req);
    await edgeRuntime.flush();

    assertEquals(
      capturedVisitsUrl.includes("is_private=eq.false"),
      true,
      'URL does not include "is_private=eq.false"'
    );
    assertEquals(
      capturedVisitsUrl.includes("ai_enabled"),
      true,
      'URL does not filter for ai_enabled profiles'
    );
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details privacy - excludes private reviews and reviews from ai_enabled=false users from Gemini prompt", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  let capturedGeminiPromptText = "";

  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request, init?: RequestInit) => {
      const urlStr = url.toString();
      if (urlStr.includes("/rest/v1/wineries")) {
        return Promise.resolve(
          new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest", enrichment_tier: "basic" }), { status: 200 })
        );
      }
      if (urlStr.includes("places.googleapis.com")) {
        return Promise.resolve(
          new Response(JSON.stringify({
            id: "ChIJtest",
            displayName: { text: "Test Winery" },
            formattedAddress: "123 Main St",
            location: { latitude: 42.1, longitude: -76.1 },
          }), { status: 200 })
        );
      }
      if (urlStr.includes("/rest/v1/visits")) {
        // Mock DB returning raw rows (testing application-level and prompt isolation)
        return Promise.resolve(
          new Response(JSON.stringify([
            { user_review: "Public opted-in review: excellent dry riesling", is_private: false, ai_enabled: true },
            { user_review: "Secret private note: bad cork", is_private: true, ai_enabled: true },
            { user_review: "User opted out of AI: nice patio", is_private: false, ai_enabled: false },
          ]), { status: 200 })
        );
      }
      if (urlStr.includes("generativelanguage.googleapis.com")) {
        try {
          const bodyObj = JSON.parse((init?.body as string) || "{}");
          capturedGeminiPromptText = bodyObj.contents?.[0]?.parts?.[0]?.text || "";
        } catch (_e) {
          // ignore json parse error
        }
        return Promise.resolve(
          new Response(JSON.stringify({
            candidates: [{ content: { parts: [{ text: JSON.stringify({ summary: "Summary" }) }] } }]
          }), { status: 200 })
        );
      }
      if (urlStr.includes("/rpc/bulk_upsert_wineries")) {
        return Promise.resolve(new Response(JSON.stringify(null), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ id: 123, google_place_id: "ChIJtest" }), { status: 200 }));
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: { placeId: "ChIJtest" },
      authHeader: "Bearer valid-user-token",
    });

    await getWineryDetailsHandler(req);
    await edgeRuntime.flush();

    assertEquals(
      capturedGeminiPromptText.includes("Public opted-in review: excellent dry riesling"),
      true,
      'Prompt must include public opted-in review'
    );
    assertEquals(
      capturedGeminiPromptText.includes("Secret private note: bad cork"),
      false,
      'Prompt includes private review text "Secret private note: bad cork"'
    );
    assertEquals(
      capturedGeminiPromptText.includes("User opted out of AI: nice patio"),
      false,
      'Prompt includes review from user who opted out of AI'
    );
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

// ============================================================================
// 4. generateSmartFallback Review Sanitization, Global Scope & Freshness Guard
// ============================================================================

Deno.test("generateSmartFallback - does not copy verbatim user review snippets into summary", async () => {
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
  });

  // Simulate Gemini API failure to trigger smart fallback
  const fetchStub = stub(
    globalThis,
    "fetch",
    () => Promise.resolve(new Response("API rate limited or unavailable", { status: 500 }))
  );

  try {
    const userReview = "The tasting room had terrible loud techno music.";
    const result = await generateGeminiSummary(
      "Test Winery",
      "123 Test Rd",
      [],
      [{ user_review: userReview }]
    );

    const summaryText = result.generative_summary?.overview?.text || "";
    assertEquals(
      summaryText.includes("Guests frequently note:"),
      false,
      'Summary text includes forbidden snippet "Guests frequently note:"'
    );
    assertEquals(
      summaryText.includes(userReview),
      false,
      `Summary text copies verbatim user review snippet: "${userReview}"`
    );
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("generateSmartFallback - does not hardcode Finger Lakes copy for wineries outside FLX", async () => {
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
  });

  const fetchStub = stub(
    globalThis,
    "fetch",
    () => Promise.resolve(new Response("API rate limited or unavailable", { status: 500 }))
  );

  try {
    const result = await generateGeminiSummary(
      "Château Margaux",
      "Margaux, 33460, France",
      [],
      []
    );

    const summaryText = result.generative_summary?.overview?.text || "";
    assertEquals(
      summaryText.includes("Finger Lakes"),
      false,
      'Summary text includes "Finger Lakes" for French winery'
    );
    assertEquals(
      result.vibe_tags.includes("Finger Lakes Wine"),
      false,
      'Vibe tags include "Finger Lakes Wine" for French winery'
    );
    const flxVarietals = result.varietals.some((v) => v.description?.includes("Finger Lakes"));
    assertEquals(
      flxVarietals,
      false,
      'Varietals descriptions refer to "Finger Lakes" for French winery'
    );
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("generateSmartFallback - returns explicit error indicator on fallback result", async () => {
  const envStub = mockDenoEnv({
    GOOGLE_MAPS_API_KEY: "test-key",
  });

  const fetchStub = stub(
    globalThis,
    "fetch",
    () => Promise.resolve(new Response("API rate limited or unavailable", { status: 500 }))
  );

  try {
    const result = await generateGeminiSummary(
      "Château Margaux",
      "Margaux, 33460, France",
      [],
      []
    );

    const hasError = typeof result.error === "string" && result.error.length > 0;
    assertEquals(
      hasError,
      true,
      "Expected error indicator on fallback result, but received undefined"
    );
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

// ============================================================================
// 5. send-social-notification Webhook Authorization Gate
// ============================================================================

Deno.test("send-social-notification auth - returns 401 when Authorization header is missing", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
    INTERNAL_WEBHOOK_SECRET: "correct-secret",
  });

  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes("/rest/v1/profiles")) {
        return Promise.resolve(
          new Response(JSON.stringify({ privacy_level: "public" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "activity-1",
          user_id: "user-1",
          privacy_level: "public",
        },
      },
      authHeader: null,
    });

    const res = await sendSocialNotificationHandler(req);
    assertEquals(res.status, 401);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification auth - returns 401 when Authorization secret is invalid", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
    INTERNAL_WEBHOOK_SECRET: "correct-secret",
  });

  const fetchStub = stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes("/rest/v1/profiles")) {
        return Promise.resolve(
          new Response(JSON.stringify({ privacy_level: "public" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    }
  );

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "activity-1",
          user_id: "user-1",
          privacy_level: "public",
        },
      },
      authHeader: "Bearer wrong-secret-token",
    });

    const res = await sendSocialNotificationHandler(req);
    assertEquals(res.status, 401);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

function stubSocialSupabaseFetch(options: {
  activityLedger?: { id: string; user_id: string; privacy_level: string } | null;
  profile?: { privacy_level: string } | null;
  follows?: Array<{ follower_id: string }>;
  friends1?: Array<{ user2_id: string }>;
  friends2?: Array<{ user1_id: string }>;
} = {}) {
  return stub(
    globalThis,
    "fetch",
    (url: string | URL | Request) => {
      const urlStr = url.toString();
      if (urlStr.includes("/rest/v1/activity_ledger")) {
        return Promise.resolve(
          new Response(JSON.stringify(options.activityLedger ?? null), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      if (urlStr.includes("/rest/v1/profiles")) {
        return Promise.resolve(
          new Response(JSON.stringify(options.profile ?? { privacy_level: "public" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      if (urlStr.includes("/rest/v1/follows")) {
        return Promise.resolve(
          new Response(JSON.stringify(options.follows ?? []), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      if (urlStr.includes("/rest/v1/friends")) {
        const isUser1 = urlStr.includes("user1_id=eq.");
        return Promise.resolve(
          new Response(
            JSON.stringify(isUser1 ? (options.friends1 ?? []) : (options.friends2 ?? [])),
            {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }
          )
        );
      }
      return Promise.reject(new Error(`Unhandled fetch to ${urlStr}`));
    }
  );
}

Deno.test("send-social-notification auth - accepts INTERNAL_WEBHOOK_SECRET, WEBHOOK_SECRET, and SUPABASE_SERVICE_ROLE_KEY", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "service-role-secret-value",
    INTERNAL_WEBHOOK_SECRET: "internal-secret-value",
    WEBHOOK_SECRET: "webhook-secret-value",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: { id: "activity-1", user_id: "user-1", privacy_level: "public" },
    profile: { privacy_level: "public" },
    follows: [{ follower_id: "follower-1" }],
  });

  try {
    for (const token of [
      "internal-secret-value",
      "webhook-secret-value",
      "service-role-secret-value",
    ]) {
      const req = createMockRequest("https://test.com", {
        body: {
          record: {
            id: "activity-1",
            user_id: "user-1",
            privacy_level: "public",
          },
        },
        authHeader: `Bearer ${token}`,
      });

      const res = await sendSocialNotificationHandler(req);
      const data = await res.json();
      assertEquals(res.status, 200, `Expected 200 for configured secret token`);
      assertEquals(data.success, true);
      assertEquals(data.count, 1);
      assertEquals("notified" in data, false);
    }
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification auth - returns 401 for malformed headers and prefix/suffix/length mismatches", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "service-role-secret-long",
    INTERNAL_WEBHOOK_SECRET: "correct-secret",
    WEBHOOK_SECRET: "webhook-secret-12345",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: { id: "activity-1", user_id: "user-1", privacy_level: "public" },
  });

  try {
    const invalidHeaders = [
      "Bearer",
      "Bearer   ",
      "Basic dXNlcjpwYXNz",
      "Bearer correct",
      "Bearer correct-secret-extra",
      "Bearer webhook-secret-1234",
      "Bearer service-role-secret-lon",
    ];

    for (const authHeader of invalidHeaders) {
      const req = createMockRequest("https://test.com", {
        body: { record: { id: "activity-1" } },
        authHeader,
      });

      const res = await sendSocialNotificationHandler(req);
      const data = await res.json();
      assertEquals(res.status, 401, `Expected 401 for header: ${authHeader}`);
      assertEquals(typeof data.error === "string" && /unauthorized/i.test(data.error), true);
    }
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification auth - returns 401 when no authorization secrets are configured", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: { id: "activity-1", user_id: "user-1", privacy_level: "public" },
  });

  try {
    for (const authHeader of ["Bearer ", "Bearer any-token"]) {
      const req = createMockRequest("https://test.com", {
        body: { record: { id: "activity-1" } },
        authHeader,
      });

      const res = await sendSocialNotificationHandler(req);
      const data = await res.json();
      assertEquals(res.status, 401);
      assertEquals(typeof data.error === "string" && /unauthorized/i.test(data.error), true);
    }
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification ledger - returns 400 when record.id is missing and issues zero DB queries", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
    WEBHOOK_SECRET: "webhook-secret",
  });

  const fetchStub = stubSocialSupabaseFetch();

  try {
    const payloads = [
      {},
      { record: {} },
      { record: { id: "" } },
      { record: { user_id: "user-1", privacy_level: "public" } },
    ];

    for (const body of payloads) {
      const req = createMockRequest("https://test.com", {
        body,
        authHeader: "Bearer webhook-secret",
      });

      const res = await sendSocialNotificationHandler(req);
      assertEquals(res.status, 400);
    }

    assertEquals(fetchStub.calls.length, 0);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification ledger - returns 404 when activity_ledger row does not exist without querying graph tables", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
    INTERNAL_WEBHOOK_SECRET: "correct-secret",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: null,
  });

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "missing-activity-id",
          user_id: "spoofed-user",
          privacy_level: "public",
        },
      },
      authHeader: "Bearer correct-secret",
    });

    const res = await sendSocialNotificationHandler(req);
    assertEquals(res.status, 404);

    const calledUrls = fetchStub.calls.map((c) => c.args[0].toString());
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/activity_ledger")), true);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/profiles")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/follows")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/friends")), false);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification ledger - returns 400 when payload record.user_id mismatches authoritative ledger row", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: {
      id: "activity-1",
      user_id: "real-owner-id",
      privacy_level: "public",
    },
  });

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "activity-1",
          user_id: "spoofed-user-id",
          privacy_level: "public",
        },
      },
      authHeader: "Bearer test-role-key",
    });

    const res = await sendSocialNotificationHandler(req);
    assertEquals(res.status, 400);

    const calledUrls = fetchStub.calls.map((c) => c.args[0].toString());
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/activity_ledger")), true);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/profiles")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/follows")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/friends")), false);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification privacy - enforces authoritative activity_ledger.privacy_level over spoofed payload", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: {
      id: "activity-1",
      user_id: "user-1",
      privacy_level: "private",
    },
    profile: { privacy_level: "public" },
    follows: [{ follower_id: "11111111-1111-4111-8111-111111111111" }],
  });

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "activity-1",
          user_id: "user-1",
          privacy_level: "public",
        },
      },
      authHeader: "Bearer test-role-key",
    });

    const res = await sendSocialNotificationHandler(req);
    const data = await res.json();

    assertEquals(res.status, 200);
    assertEquals(data.success, true);
    assertEquals(data.count, 0);
    assertEquals(data.message, "Activity is private, no notifications sent.");
    assertEquals("notified" in data, false);

    const calledUrls = fetchStub.calls.map((c) => c.args[0].toString());
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/profiles")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/follows")), false);
    assertEquals(calledUrls.some((u) => u.includes("/rest/v1/friends")), false);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("send-social-notification privacy - omits notified array and all friend-graph UUIDs from HTTP response", async () => {
  const actorUuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const followerUuid = "11111111-1111-4111-8111-111111111111";
  const friend1Uuid = "22222222-2222-4222-8222-222222222222";
  const friend2Uuid = "33333333-3333-4333-8333-333333333333";

  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const fetchStub = stubSocialSupabaseFetch({
    activityLedger: {
      id: "activity-1",
      user_id: actorUuid,
      privacy_level: "public",
    },
    profile: { privacy_level: "public" },
    follows: [{ follower_id: followerUuid }],
    friends1: [{ user2_id: friend1Uuid }],
    friends2: [{ user1_id: friend2Uuid }],
  });

  try {
    const req = createMockRequest("https://test.com", {
      body: {
        record: {
          id: "activity-1",
          user_id: actorUuid,
          privacy_level: "public",
        },
      },
      authHeader: "Bearer test-role-key",
    });

    const res = await sendSocialNotificationHandler(req);
    const data = await res.json();
    const serialized = JSON.stringify(data);

    assertEquals(res.status, 200);
    assertEquals(data.success, true);
    assertEquals(data.count, 3);
    assertEquals("notified" in data, false);
    assertEquals(data.notified, undefined);
    assertEquals(serialized.includes(actorUuid), false);
    assertEquals(serialized.includes(followerUuid), false);
    assertEquals(serialized.includes(friend1Uuid), false);
    assertEquals(serialized.includes(friend2Uuid), false);
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});
