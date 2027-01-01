import { assertEquals } from 'std/testing/asserts.ts';
import { stub, type Stub } from 'std/testing/mock.ts';
import {
  constantTimeEqual,
  requireAuthenticatedUser,
  verifyBearerSecret,
} from './auth.ts';

Deno.test("auth - constantTimeEqual returns true for identical ASCII and UTF-8 strings", async () => {
  assertEquals(await constantTimeEqual("super-secret-token", "super-secret-token"), true);
  assertEquals(await constantTimeEqual("", ""), true);
  assertEquals(await constantTimeEqual("🔐tök€n-αβγ-123", "🔐tök€n-αβγ-123"), true);
});

Deno.test("auth - constantTimeEqual returns false for same-length and differing-length mismatches without throwing", async () => {
  assertEquals(await constantTimeEqual("abcdef", "abcdeg"), false);
  assertEquals(await constantTimeEqual("secret", "secret-suffix"), false);
  assertEquals(await constantTimeEqual("secret-suffix", "secret"), false);
  assertEquals(await constantTimeEqual("", "non-empty"), false);
  assertEquals(await constantTimeEqual("non-empty", ""), false);
  assertEquals(await constantTimeEqual("secret", "secret "), false);
  assertEquals(await constantTimeEqual(" secret", "secret"), false);
});

Deno.test("auth - verifyBearerSecret rejects missing, malformed, and non-Bearer headers", async () => {
  const candidates = ["internal-secret", "webhook-secret"];

  assertEquals(await verifyBearerSecret(null, candidates), false);
  assertEquals(await verifyBearerSecret("", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer   ", candidates), false);
  assertEquals(await verifyBearerSecret("Basic aW50ZXJuYWwtc2VjcmV0", candidates), false);
  assertEquals(await verifyBearerSecret("Token internal-secret", candidates), false);
});

Deno.test("auth - verifyBearerSecret rejects when candidateSecrets is empty or only blank values", async () => {
  assertEquals(await verifyBearerSecret("Bearer anything", []), false);
  assertEquals(await verifyBearerSecret("Bearer ", []), false);
  assertEquals(
    await verifyBearerSecret("Bearer anything", [undefined, null, "", "   ", "\t"]),
    false,
  );
  assertEquals(
    await verifyBearerSecret("Bearer    ", [undefined, null, "", "   "]),
    false,
  );
});

Deno.test("auth - verifyBearerSecret accepts matching secret in any candidate slot", async () => {
  const candidates = ["short", undefined, "medium-webhook-secret", null, "very-long-service-role-key-value"];

  assertEquals(await verifyBearerSecret("Bearer short", candidates), true);
  assertEquals(await verifyBearerSecret("Bearer medium-webhook-secret", candidates), true);
  assertEquals(await verifyBearerSecret("Bearer very-long-service-role-key-value", candidates), true);
  assertEquals(await verifyBearerSecret("Bearer  medium-webhook-secret ", candidates), true);
});

Deno.test("auth - verifyBearerSecret rejects prefix, suffix, and off-by-one mismatches", async () => {
  const candidates = ["correct-secret-1", "longer-webhook-secret-2"];

  assertEquals(await verifyBearerSecret("Bearer correct-secret-", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer correct-secret-1-extra", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer correct-secret-2", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer longer-webhook-secret", candidates), false);
  assertEquals(await verifyBearerSecret("Bearer wrong", candidates), false);
});

const TEST_CORS_HEADERS: Record<string, string> = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type, x-skip-sw-interception',
};

const TEST_SUPABASE_URL = 'https://test.supabase.co';
const TEST_ANON_KEY = 'test-anon-key';
const TEST_SERVICE_ROLE_KEY = 'test-service-role-key';
const MOCK_USER_ID = '11111111-1111-4111-8111-111111111111';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function createMockGoTrueUser(): Record<string, unknown> {
  return {
    id: MOCK_USER_ID,
    aud: 'authenticated',
    role: 'authenticated',
    email: 'test@example.com',
  };
}

function stubExactDenoEnv(vars: Record<string, string | undefined>): Stub {
  return stub(Deno.env, 'get', (key: string) =>
    Object.prototype.hasOwnProperty.call(vars, key) ? vars[key] : undefined
  );
}

function createAuthRequest(authHeader: string | null): Request {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (authHeader !== null) {
    headers['Authorization'] = authHeader;
  }
  return new Request('https://test.com/functions/v1/test', {
    method: 'POST',
    headers,
  });
}

function createRequestWithRawAuthHeader(
  rawAuthHeader: string,
): { req: Request; restore: () => void } {
  const req = new Request('https://test.com/functions/v1/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  const headerStub = stub(req.headers, 'get', (name: string) =>
    name.toLowerCase() === 'authorization' ? rawAuthHeader : null
  );
  return {
    req,
    restore: () => headerStub.restore(),
  };
}

function extractRequestHeader(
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

function assertCorsHeaders(res: Response, expected: Record<string, string>): void {
  for (const [headerName, expectedValue] of Object.entries(expected)) {
    assertEquals(
      res.headers.get(headerName),
      expectedValue,
      `Expected header "${headerName}" to equal "${expectedValue}"`,
    );
  }
}

function assertJsonErrorIncludes(body: unknown, pattern: RegExp): void {
  assertEquals(isRecord(body), true, 'Expected JSON response body to be an object');
  const errorValue = isRecord(body) ? body.error : undefined;
  assertEquals(
    typeof errorValue === 'string' && pattern.test(errorValue),
    true,
    `Expected error message to match ${pattern}, got: ${String(errorValue)}`,
  );
}

Deno.test('auth - requireAuthenticatedUser accepts valid Bearer variants and normalizes outgoing GoTrue header', async () => {
  const validCases: Array<{ label: string; header: string; raw: boolean }> = [
    { label: 'standard Bearer', header: 'Bearer valid-token', raw: false },
    { label: 'lowercase bearer', header: 'bearer valid-token', raw: false },
    { label: 'surrounding whitespace raw', header: '  bearer  valid-token  ', raw: true },
  ];

  for (const testCase of validCases) {
    const envStub = stubExactDenoEnv({
      SUPABASE_URL: TEST_SUPABASE_URL,
      SUPABASE_ANON_KEY: TEST_ANON_KEY,
      SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
    });

    const captured: { url: string; auth: string | null; apiKey: string | null } = {
      url: '',
      auth: null,
      apiKey: null,
    };

    const fetchStub = stub(
      globalThis,
      'fetch',
      (input: string | URL | Request, init?: RequestInit) => {
        captured.url = input.toString();
        captured.auth = extractRequestHeader(input, init, 'authorization');
        captured.apiKey = extractRequestHeader(input, init, 'apikey');
        return Promise.resolve(
          new Response(JSON.stringify(createMockGoTrueUser()), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      },
    );

    const rawReq = testCase.raw ? createRequestWithRawAuthHeader(testCase.header) : null;
    const req = rawReq ? rawReq.req : createAuthRequest(testCase.header);

    try {
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.response, undefined, `Expected no error response for ${testCase.label}`);
      assertEquals(result.user?.id, MOCK_USER_ID, `Expected user id for ${testCase.label}`);
      assertEquals(captured.url.includes('/auth/v1/user'), true, `Expected GoTrue /auth/v1/user call for ${testCase.label}`);
      assertEquals(captured.auth, 'Bearer valid-token', `Expected normalized Authorization header for ${testCase.label}`);
      assertEquals(captured.apiKey, TEST_ANON_KEY, `Expected configured anon apikey for ${testCase.label}`);
    } finally {
      if (rawReq) {
        rawReq.restore();
      }
      fetchStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('auth - requireAuthenticatedUser rejects missing, malformed, non-Bearer, blank, and whitespace tokens with 401 and zero fetch calls', async () => {
  const invalidCases: Array<{ label: string; header: string | null; raw: boolean }> = [
    { label: 'null header', header: null, raw: false },
    { label: 'empty header', header: '', raw: false },
    { label: 'bare Bearer', header: 'Bearer', raw: false },
    { label: 'blank Bearer', header: 'Bearer   ', raw: false },
    { label: 'Basic scheme', header: 'Basic dXNlcjpwYXNz', raw: false },
    { label: 'Token scheme', header: 'Token valid-token', raw: false },
    { label: 'embedded space', header: 'Bearer tok1 tok2', raw: false },
    { label: 'embedded newline', header: 'Bearer tok1\ntok2', raw: true },
    { label: 'embedded carriage return', header: 'Bearer tok1\rtok2', raw: true },
  ];

  for (const testCase of invalidCases) {
    const envStub = stubExactDenoEnv({
      SUPABASE_URL: TEST_SUPABASE_URL,
      SUPABASE_ANON_KEY: TEST_ANON_KEY,
      SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
    });

    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.reject(new Error(`Unexpected fetch for ${testCase.label}`)),
    );

    const rawReq = testCase.raw && testCase.header !== null
      ? createRequestWithRawAuthHeader(testCase.header)
      : null;
    const req = rawReq ? rawReq.req : createAuthRequest(testCase.header);

    try {
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.user, undefined, `Expected no user for ${testCase.label}`);
      assertEquals(result.response?.status, 401, `Expected 401 for ${testCase.label}`);
      if (result.response) {
        assertCorsHeaders(result.response, TEST_CORS_HEADERS);
        const body: unknown = await result.response.json();
        assertJsonErrorIncludes(body, /unauthorized/i);
      }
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

Deno.test('auth - requireAuthenticatedUser returns 401 with CORS headers for invalid token or 200 payload missing user.id', async () => {
  const cases: Array<{ label: string; status: number; payload: Record<string, unknown> }> = [
    { label: 'GoTrue 401 invalid token', status: 401, payload: { message: 'Invalid token' } },
    { label: 'GoTrue 200 missing id', status: 200, payload: { email: 'missing-id@example.com' } },
    { label: 'GoTrue 200 blank id', status: 200, payload: { id: '', email: 'empty-id@example.com' } },
  ];

  for (const testCase of cases) {
    const envStub = stubExactDenoEnv({
      SUPABASE_URL: TEST_SUPABASE_URL,
      SUPABASE_ANON_KEY: TEST_ANON_KEY,
      SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
    });

    const fetchStub = stub(
      globalThis,
      'fetch',
      () => Promise.resolve(
        new Response(JSON.stringify(testCase.payload), {
          status: testCase.status,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );

    try {
      const req = createAuthRequest('Bearer some-token');
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.user, undefined, `Expected no user for ${testCase.label}`);
      assertEquals(result.response?.status, 401, `Expected 401 for ${testCase.label}`);
      if (result.response) {
        assertCorsHeaders(result.response, TEST_CORS_HEADERS);
        const body: unknown = await result.response.json();
        assertJsonErrorIncludes(body, /unauthorized/i);
      }
    } finally {
      fetchStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('auth - requireAuthenticatedUser returns 500 without leaking env names when Supabase env vars are missing or blank', async () => {
  const envCases: Array<{ label: string; vars: Record<string, string | undefined> }> = [
    {
      label: 'SUPABASE_URL omitted',
      vars: {
        SUPABASE_ANON_KEY: TEST_ANON_KEY,
        SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
      },
    },
    {
      label: 'SUPABASE_URL empty',
      vars: {
        SUPABASE_URL: '',
        SUPABASE_ANON_KEY: TEST_ANON_KEY,
        SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
      },
    },
    {
      label: 'SUPABASE_URL whitespace',
      vars: {
        SUPABASE_URL: '   ',
        SUPABASE_ANON_KEY: TEST_ANON_KEY,
        SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
      },
    },
    {
      label: 'both keys omitted',
      vars: {
        SUPABASE_URL: TEST_SUPABASE_URL,
      },
    },
    {
      label: 'both keys empty',
      vars: {
        SUPABASE_URL: TEST_SUPABASE_URL,
        SUPABASE_ANON_KEY: '',
        SUPABASE_SERVICE_ROLE_KEY: '',
      },
    },
    {
      label: 'both keys whitespace',
      vars: {
        SUPABASE_URL: TEST_SUPABASE_URL,
        SUPABASE_ANON_KEY: '   ',
        SUPABASE_SERVICE_ROLE_KEY: '\t  ',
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
      const req = createAuthRequest('Bearer valid-token');
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.user, undefined, `Expected no user for ${envCase.label}`);
      assertEquals(result.response?.status, 500, `Expected 500 for ${envCase.label}`);
      if (result.response) {
        assertCorsHeaders(result.response, TEST_CORS_HEADERS);
        const body: unknown = await result.response.json();
        assertEquals(isRecord(body), true, `Expected JSON object for ${envCase.label}`);
        const errorText = isRecord(body) && typeof body.error === 'string' ? body.error : '';
        assertEquals(errorText.trim().length > 0, true, `Expected non-empty error for ${envCase.label}`);
        assertEquals(errorText.includes('SUPABASE_URL'), false);
        assertEquals(errorText.includes('SUPABASE_ANON_KEY'), false);
        assertEquals(errorText.includes('SUPABASE_SERVICE_ROLE_KEY'), false);
        assertEquals(errorText.includes(TEST_ANON_KEY), false);
        assertEquals(errorText.includes(TEST_SERVICE_ROLE_KEY), false);
        assertEquals(errorText.includes(TEST_SUPABASE_URL), false);
      }
      assertEquals(consoleErrorStub.calls.length >= 1, true, `Expected console.error diagnostic for ${envCase.label}`);
      assertEquals(fetchStub.calls.length, 0, `Expected zero fetch calls for ${envCase.label}`);
    } finally {
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('auth - requireAuthenticatedUser falls back to SUPABASE_SERVICE_ROLE_KEY when SUPABASE_ANON_KEY is empty or whitespace', async () => {
  const anonKeyValues = ['', '   '];

  for (const anonKeyValue of anonKeyValues) {
    const envStub = stubExactDenoEnv({
      SUPABASE_URL: TEST_SUPABASE_URL,
      SUPABASE_ANON_KEY: anonKeyValue,
      SUPABASE_SERVICE_ROLE_KEY: 'fallback-service-role-key',
    });

    const captured: { apiKey: string | null } = { apiKey: null };
    const fetchStub = stub(
      globalThis,
      'fetch',
      (input: string | URL | Request, init?: RequestInit) => {
        captured.apiKey = extractRequestHeader(input, init, 'apikey');
        return Promise.resolve(
          new Response(JSON.stringify(createMockGoTrueUser()), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      },
    );

    try {
      const req = createAuthRequest('Bearer valid-token');
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.response, undefined);
      assertEquals(result.user?.id, MOCK_USER_ID);
      assertEquals(captured.apiKey, 'fallback-service-role-key');
    } finally {
      fetchStub.restore();
      envStub.restore();
    }
  }
});

Deno.test('auth - requireAuthenticatedUser returns 503 with CORS headers when GoTrue returns 500, 429, or fetch throws', async () => {
  const failureCases: Array<{ label: string; handler: () => Promise<Response> }> = [
    {
      label: 'GoTrue 500',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'GoTrue database outage' }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    },
    {
      label: 'GoTrue 429',
      handler: () => Promise.resolve(
        new Response(JSON.stringify({ message: 'Too many requests' }), {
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
      SUPABASE_URL: TEST_SUPABASE_URL,
      SUPABASE_ANON_KEY: TEST_ANON_KEY,
      SUPABASE_SERVICE_ROLE_KEY: TEST_SERVICE_ROLE_KEY,
    });
    const consoleErrorStub = stub(console, 'error', () => undefined);
    const fetchStub = stub(globalThis, 'fetch', () => failureCase.handler());

    try {
      const req = createAuthRequest('Bearer valid-token');
      const result = await requireAuthenticatedUser(req, TEST_CORS_HEADERS);
      assertEquals(result.user, undefined, `Expected no user for ${failureCase.label}`);
      assertEquals(result.response?.status, 503, `Expected 503 for ${failureCase.label}`);
      if (result.response) {
        assertCorsHeaders(result.response, TEST_CORS_HEADERS);
        const body: unknown = await result.response.json();
        assertJsonErrorIncludes(body, /unavailable/i);
      }
      assertEquals(consoleErrorStub.calls.length >= 1, true, `Expected console.error diagnostic for ${failureCase.label}`);
    } finally {
      fetchStub.restore();
      consoleErrorStub.restore();
      envStub.restore();
    }
  }
});
