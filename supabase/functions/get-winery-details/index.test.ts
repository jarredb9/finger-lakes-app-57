import { assertEquals, assertNotEquals } from "std/testing/asserts.ts";
import { stub } from 'std/testing/mock.ts';
import { handler } from "./index.ts";
import { mockDenoEnv, mockFetch } from "../_shared/testing-helpers.ts";
import { normalizeGooglePlaceV1 } from "../_shared/normalization.ts";
import { shouldEnrich } from "../_shared/enrichment.ts";

Deno.test("get-winery-details - successful fetch (lazy enrichment)", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GEMINI_API_KEY: "AQ.test-key-mock-12345",
    GOOGLE_MAPS_API_KEY: "AIzaSyDtRMuqE7KeLC_mock",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const googlePlace = {
    id: "ChIJtest",
    displayName: { text: "Test Winery Enriched" },
    formattedAddress: "123 Test St",
    location: { latitude: 42.1, longitude: -76.1 },
    rating: 4.5,
    userRatingCount: 150,
    photos: [
      { name: "places/ChIJtest/photos/photo_123" }
    ],
  };

  // Sequence:
  // 1. Initial select (returns null or basic to trigger enrichment)
  // 2. RPC (returns void/null)
  // 3. Final select (returns enriched)
  const supabaseResponses = [
    null, // Initial select: Not found
    null, // RPC: Success
    {
      id: 123,
      google_place_id: "ChIJtest",
      name: "Test Winery Enriched",
      enrichment_tier: "enriched",
      google_rating: 4.5,
      user_rating_count: 150,
      last_enriched_at: new Date().toISOString(),
      primary_photo_reference: "places/ChIJtest/photos/photo_123",
      photo_references: ["places/ChIJtest/photos/photo_123"],
    }
  ];

  const fetchStub = mockFetch(googlePlace, supabaseResponses);

  try {
    const req = new Request("https://test.com", {
      method: "POST",
      headers: { Authorization: "Bearer test-jwt-token" },
      body: JSON.stringify({ placeId: "ChIJtest" }),
    });

    const res = await handler(req);
    const data = await res.json();

    assertEquals(res.status, 200);
    assertEquals(data.id, "ChIJtest");
    assertEquals(data.dbId, 123);
    assertEquals(data.enrichment_tier, "enriched");
    assertEquals(data.google_rating, 4.5);
    assertEquals(data.user_rating_count, 150);
    assertEquals(data.primary_photo_reference, "places/ChIJtest/photos/photo_123");
    assertEquals(data.photo_references, ["places/ChIJtest/photos/photo_123"]);
    assertEquals(data.ai_enrichment_pending, true);

    // Assert bulk_upsert_wineries RPC payload
    const rpcCall = fetchStub.calls.find((call) =>
      call.args[0].toString().includes("/rpc/bulk_upsert_wineries")
    );
    assertNotEquals(rpcCall, undefined, "bulk_upsert_wineries RPC was not invoked");
    const rpcBody = parseJsonBody(rpcCall?.args[1]?.body);
    assertEquals(isRecord(rpcBody) && Array.isArray(rpcBody.p_wineries_data), true);
    if (!isRecord(rpcBody) || !Array.isArray(rpcBody.p_wineries_data)) return;
    const upsertedWinery = rpcBody.p_wineries_data[0];
    assertEquals(isRecord(upsertedWinery), true);
    if (!isRecord(upsertedWinery)) return;
    assertEquals(upsertedWinery.last_enriched_at, null);
    assertEquals(upsertedWinery.opening_hours, null);
    assertEquals(upsertedWinery.opening_hours_status, 'unlisted');

    await edgeRuntime.flush();

    const patchCall = fetchStub.calls.find((call) => {
      const urlStr = call.args[0].toString();
      const method = (call.args[1]?.method ?? (call.args[0] instanceof Request ? call.args[0].method : 'GET')).toUpperCase();
      return urlStr.includes('/rest/v1/wineries') && method === 'PATCH';
    });
    assertNotEquals(patchCall, undefined, 'background PATCH to /rest/v1/wineries was not invoked');
    const patchBody = parseJsonBody(patchCall?.args[1]?.body);
    assertEquals(isRecord(patchBody), true);
    if (!isRecord(patchBody)) return;
    assertEquals(typeof patchBody.last_enriched_at, 'string', 'last_enriched_at should be set on successful enrichment');
    if (typeof patchBody.last_enriched_at === 'string') {
      assertEquals(Number.isNaN(Date.parse(patchBody.last_enriched_at)), false);
    }
    assertNotEquals(patchBody.generative_summary, null, 'generative_summary should be present on success');
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details - Gemini enrichment failure leaves last_enriched_at as null and does not save fallback boilerplate", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GEMINI_API_KEY: "AQ.test-key-mock-12345",
    GOOGLE_MAPS_API_KEY: "AIzaSyDtRMuqE7KeLC_mock",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const googlePlace = {
    id: "ChIJtest",
    displayName: { text: "Test Winery Gemini Down" },
    formattedAddress: "123 Test St",
    location: { latitude: 42.1, longitude: -76.1 },
    rating: 4.5,
    userRatingCount: 150,
  };

  const supabaseResponses = [
    null, // Initial select: not found
    null, // RPC: Success
    {
      id: 123,
      google_place_id: "ChIJtest",
      name: "Test Winery Gemini Down",
      enrichment_tier: "enriched",
      last_enriched_at: null,
      generative_summary: null,
    }
  ];

  // Simulate Gemini API outage (500)
  const fetchStub = mockFetch(googlePlace, supabaseResponses, {
    status: 500,
    data: { error: { code: 500, message: "Gemini server error" } }
  });

  try {
    const req = new Request("https://test.com", {
      method: "POST",
      headers: { Authorization: "Bearer test-jwt-token" },
      body: JSON.stringify({ placeId: "ChIJtest" }),
    });

    const res = await handler(req);
    assertEquals(res.status, 200);

    const rpcCall = fetchStub.calls.find((call) =>
      call.args[0].toString().includes("/rpc/bulk_upsert_wineries")
    );
    assertNotEquals(rpcCall, undefined, "bulk_upsert_wineries RPC was not invoked");
    const rpcBody = parseJsonBody(rpcCall?.args[1]?.body);
    assertEquals(isRecord(rpcBody) && Array.isArray(rpcBody.p_wineries_data), true);
    if (!isRecord(rpcBody) || !Array.isArray(rpcBody.p_wineries_data)) return;
    const upsertedWinery = rpcBody.p_wineries_data[0];
    assertEquals(isRecord(upsertedWinery), true);
    if (!isRecord(upsertedWinery)) return;

    assertEquals(upsertedWinery.last_enriched_at, null, "last_enriched_at must be null when Gemini fails");
    assertEquals(upsertedWinery.generative_summary, null, "fallback boilerplate must not be written to database on failure");

    await edgeRuntime.flush();

    const patchCalls = fetchStub.calls.filter((call) => {
      const urlStr = call.args[0].toString();
      const method = (call.args[1]?.method ?? (call.args[0] instanceof Request ? call.args[0].method : 'GET')).toUpperCase();
      return urlStr.includes('/rest/v1/wineries') && method === 'PATCH';
    });
    assertEquals(patchCalls.length, 0, 'background PATCH must not be issued when Gemini fails');
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details - Gemini failure preserves existing genuine summary and stamps last_enriched_at immediately", async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = mockDenoEnv({
    GEMINI_API_KEY: "AQ.test-key-mock-12345",
    GOOGLE_MAPS_API_KEY: "AIzaSyDtRMuqE7KeLC_mock",
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });

  const googlePlace = {
    id: "ChIJtest",
    displayName: { text: "Test Winery Existing Genuine" },
    formattedAddress: "123 Test St",
    location: { latitude: 42.1, longitude: -76.1 },
    rating: 4.5,
    userRatingCount: 150,
  };

  const existingGenuineSummary = { overview: { text: "Hand-crafted dry riesling with slate minerality." } };

  const supabaseResponses = [
    {
      id: 123,
      google_place_id: "ChIJtest",
      name: "Test Winery Existing Genuine",
      enrichment_tier: "basic",
      last_enriched_at: null,
      generative_summary: existingGenuineSummary,
    },
    null, // RPC: Success
    {
      id: 123,
      google_place_id: "ChIJtest",
      name: "Test Winery Existing Genuine",
      enrichment_tier: "enriched",
      last_enriched_at: new Date().toISOString(),
      generative_summary: existingGenuineSummary,
    }
  ];

  // Simulate Gemini API outage (500)
  const fetchStub = mockFetch(googlePlace, supabaseResponses, {
    status: 500,
    data: { error: { code: 500, message: "Gemini server error" } }
  });

  try {
    const req = new Request("https://test.com", {
      method: "POST",
      headers: { Authorization: "Bearer test-jwt-token" },
      body: JSON.stringify({ placeId: "ChIJtest" }),
    });

    const res = await handler(req);
    assertEquals(res.status, 200);

    const rpcCall = fetchStub.calls.find((call) =>
      call.args[0].toString().includes("/rpc/bulk_upsert_wineries")
    );
    assertNotEquals(rpcCall, undefined, "bulk_upsert_wineries RPC was not invoked");
    const rpcBody = parseJsonBody(rpcCall?.args[1]?.body);
    assertEquals(isRecord(rpcBody) && Array.isArray(rpcBody.p_wineries_data), true);
    if (!isRecord(rpcBody) || !Array.isArray(rpcBody.p_wineries_data)) return;
    const upsertedWinery = rpcBody.p_wineries_data[0];
    assertEquals(isRecord(upsertedWinery), true);
    if (!isRecord(upsertedWinery)) return;

    assertEquals(typeof upsertedWinery.last_enriched_at, 'string', 'last_enriched_at must be stamped immediately on path (c) to prevent repeated Places billing');
    const summary = upsertedWinery.generative_summary;
    assertEquals(
      isRecord(summary) && isRecord(summary.overview) ? summary.overview.text : undefined,
      "Hand-crafted dry riesling with slate minerality.",
      "existing genuine summary must be preserved when Gemini fails"
    );

    await edgeRuntime.flush();

    const patchCalls = fetchStub.calls.filter((call) => {
      const urlStr = call.args[0].toString();
      const method = (call.args[1]?.method ?? (call.args[0] instanceof Request ? call.args[0].method : 'GET')).toUpperCase();
      return urlStr.includes('/rest/v1/wineries') && method === 'PATCH';
    });
    assertEquals(patchCalls.length, 0, 'background PATCH must not overwrite existing summary or roll back last_enriched_at on Gemini failure');
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details - missing API key", async () => {
  const envStub = mockDenoEnv({
    SUPABASE_URL: "https://test.supabase.co",
    SUPABASE_SERVICE_ROLE_KEY: "test-role-key",
  });
  const fetchStub = mockFetch(null, null);

  try {
    const req = new Request("https://test.com", {
      method: "POST",
      headers: { Authorization: "Bearer test-jwt-token" },
      body: JSON.stringify({ placeId: "ChIJtest" }),
    });

    const res = await handler(req);
    const data = await res.json();

    // The handler should fail before the second fetch if API key is missing
    // But since it tries to check cache first, it might fail there if Supabase isn't mocked.
    // If we mock Supabase to return nothing (404/empty), it will proceed to enrichment and fail there.
  } finally {
    envStub.restore();
    fetchStub.restore();
  }
});

Deno.test("get-winery-details handler - OPTIONS preflight checks", async () => {
  const req = new Request("https://test.com", {
    method: "OPTIONS",
    headers: {
      "Access-Control-Request-Method": "POST",
      "Access-Control-Request-Headers": "authorization, x-client-info, apikey, content-type, x-skip-sw-interception"
    }
  });

  const res = await handler(req);
  assertEquals(res.status, 200);
  const allowHeaders = res.headers.get("Access-Control-Allow-Headers") || "";
  assertEquals(allowHeaders.toLowerCase().includes("x-skip-sw-interception"), true);
});

Deno.test("normalizeGooglePlaceV1 - maps rating and userRatingCount correctly", () => {
  const place = {
    id: "ChIJtest",
    displayName: { text: "Test Winery" },
    formattedAddress: "123 Test St",
    location: { latitude: 42.1, longitude: -76.1 },
    rating: 4.5,
    userRatingCount: 150,
  };
  const normalized = normalizeGooglePlaceV1(place, 'enriched');
  assertEquals(normalized.google_rating, 4.5);
  assertEquals(normalized.user_rating_count, 150);
});

Deno.test("normalizeGooglePlaceV1 - normalizes zero and undefined rating to null", () => {
  const placeWithoutRating = {
    id: "ChIJunrated",
    displayName: { text: "Unrated Winery" },
    formattedAddress: "456 Test St",
    location: { latitude: 42.2, longitude: -76.2 },
  };
  const normalized1 = normalizeGooglePlaceV1(placeWithoutRating, 'basic');
  assertEquals(normalized1.google_rating, null);
  assertEquals(normalized1.user_rating_count, null);

  const placeWithZero = {
    ...placeWithoutRating,
    rating: 0,
    userRatingCount: 0,
  };
  const normalized2 = normalizeGooglePlaceV1(placeWithZero, 'basic');
  assertEquals(normalized2.google_rating, null);
  assertEquals(normalized2.user_rating_count, null);
});

Deno.test("shouldEnrich - respects freshness for unrated wineries with null ratings", () => {
  const freshUnratedWinery = {
    enrichment_tier: 'enriched',
    reviews: [],
    user_rating_count: null,
    google_rating: null,
    generative_summary: 'AI summary',
    primary_photo_reference: 'photo_ref_123',
    opening_hours: { weekdayDescriptions: ['Monday: 10:00 AM – 5:00 PM'] },
    opening_hours_status: 'available',
    last_enriched_at: new Date().toISOString(),
  };
  assertEquals(shouldEnrich(freshUnratedWinery), false);

  const corruptedWineryWithZero = {
    ...freshUnratedWinery,
    google_rating: 0,
  };
  assertEquals(shouldEnrich(corruptedWineryWithZero), true);
});

interface EdgeRuntimeMock {
  waitUntil: (promise: Promise<unknown>) => void;
}

interface EdgeRuntimeHarness {
  pendingTasks: Promise<unknown>[];
  flush: () => Promise<void>;
  restore: () => void;
}

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason?: unknown) => void;
  isSettled: () => boolean;
}

type NonBlockingOutcome =
  | { timedOut: false; response: Response }
  | { timedOut: true };

interface CapturedWineryPatch {
  url: string;
  body: Record<string, unknown>;
}

interface MockVisitRow {
  user_review: string;
  is_private: boolean;
  ai_enabled: boolean;
  profiles?: { ai_enabled: boolean };
}

interface WineryDetailsRouterConfig {
  dbId: number;
  initialWinery: Record<string, unknown> | null;
  googlePlace: Record<string, unknown>;
  visits?: MockVisitRow[];
  geminiHandler: (promptText: string) => Promise<Response>;
}

interface WineryDetailsRouterCapture {
  fetchStub: { restore: () => void };
  getPlacesCallCount: () => number;
  getGeminiCallCount: () => number;
  placesUrls: string[];
  rpcPayloads: Array<Record<string, unknown>>;
  patchCalls: CapturedWineryPatch[];
  visitsUrls: string[];
  geminiPrompts: string[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseJsonBody(body: BodyInit | null | undefined): unknown {
  return typeof body === 'string' ? JSON.parse(body) : undefined;
}

function isoDaysAgo(days: number): string {
  return new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString();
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

function createDeferred<T>(): Deferred<T> {
  let settled = false;
  let resolveFn: (value: T) => void = () => {};
  let rejectFn: (reason?: unknown) => void = () => {};
  const promise = new Promise<T>((resolve, reject) => {
    resolveFn = (value: T) => {
      if (!settled) {
        settled = true;
        resolve(value);
      }
    };
    rejectFn = (reason?: unknown) => {
      if (!settled) {
        settled = true;
        reject(reason);
      }
    };
  });

  return {
    promise,
    resolve: resolveFn,
    reject: rejectFn,
    isSettled: () => settled,
  };
}

async function awaitNonBlockingResponse(
  responsePromise: Promise<Response>,
  timeoutMs = 200,
): Promise<NonBlockingOutcome> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  const timeoutPromise = new Promise<NonBlockingOutcome>((resolve) => {
    timeoutId = setTimeout(() => resolve({ timedOut: true }), timeoutMs);
  });
  const responseOutcomePromise = responsePromise.then(
    (response): NonBlockingOutcome => ({ timedOut: false, response }),
  );
  try {
    return await Promise.race([responseOutcomePromise, timeoutPromise]);
  } finally {
    if (timeoutId !== undefined) {
      clearTimeout(timeoutId);
    }
  }
}

function buildGeminiSuccessResponse(payload: {
  summary: string;
  vibe_tags: string[];
  varietals: Array<{ name: string; sweetness?: number; body?: number }>;
}): Response {
  return new Response(
    JSON.stringify({
      candidates: [
        {
          content: {
            parts: [
              {
                text: JSON.stringify(payload),
              },
            ],
          },
        },
      ],
    }),
    {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    },
  );
}

function buildGeminiErrorResponse(status = 500, message = 'Gemini server error'): Response {
  return new Response(
    JSON.stringify({ error: { code: status, message } }),
    {
      status,
      headers: { 'Content-Type': 'application/json' },
    },
  );
}

function mergeDefinedEntries(
  base: Record<string, unknown> | null,
  overlay: Record<string, unknown> | null,
  dbId: number,
): Record<string, unknown> {
  const merged: Record<string, unknown> = {};
  if (base) {
    for (const [key, value] of Object.entries(base)) {
      if (value !== undefined) {
        merged[key] = value;
      }
    }
  }
  if (overlay) {
    for (const [key, value] of Object.entries(overlay)) {
      if (value !== undefined) {
        merged[key] = value;
      }
    }
  }
  merged.id = dbId;
  return merged;
}

function extractGeminiPromptText(body: BodyInit | null | undefined): string {
  const parsed = parseJsonBody(body);
  if (!isRecord(parsed) || !Array.isArray(parsed.contents)) return '';
  const firstContent = parsed.contents[0];
  if (!isRecord(firstContent) || !Array.isArray(firstContent.parts)) return '';
  const firstPart = firstContent.parts[0];
  if (!isRecord(firstPart) || typeof firstPart.text !== 'string') return '';
  return firstPart.text;
}

function createWineryDetailsRouter(config: WineryDetailsRouterConfig): WineryDetailsRouterCapture {
  let placesCallCount = 0;
  let geminiCallCount = 0;
  let wineryGetCount = 0;
  let lastUpsertedWinery: Record<string, unknown> | null = null;
  const placesUrls: string[] = [];
  const rpcPayloads: Array<Record<string, unknown>> = [];
  const patchCalls: CapturedWineryPatch[] = [];
  const visitsUrls: string[] = [];
  const geminiPrompts: string[] = [];

  const fetchStub = stub(
    globalThis,
    'fetch',
    (url: string | URL | Request, init?: RequestInit) => {
      const urlStr = url.toString();
      const method = (init?.method ?? (url instanceof Request ? url.method : 'GET')).toUpperCase();

      if (urlStr.includes('/auth/v1/user')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ id: 'mock-user-id', email: 'test@example.com' }),
            {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            },
          ),
        );
      }

      if (urlStr.includes('places.googleapis.com')) {
        placesCallCount++;
        placesUrls.push(urlStr);
        return Promise.resolve(
          new Response(JSON.stringify(config.googlePlace), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }

      if (urlStr.includes('generativelanguage.googleapis.com')) {
        geminiCallCount++;
        const promptText = extractGeminiPromptText(init?.body);
        geminiPrompts.push(promptText);
        return config.geminiHandler(promptText);
      }

      if (urlStr.includes('/rest/v1/visits')) {
        visitsUrls.push(urlStr);
        return Promise.resolve(
          new Response(JSON.stringify(config.visits ?? []), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }

      if (urlStr.includes('/rpc/bulk_upsert_wineries')) {
        const parsed = parseJsonBody(init?.body);
        if (isRecord(parsed) && Array.isArray(parsed.p_wineries_data)) {
          const firstEntry = parsed.p_wineries_data[0];
          if (isRecord(firstEntry)) {
            rpcPayloads.push(firstEntry);
            lastUpsertedWinery = firstEntry;
          }
        }
        return Promise.resolve(
          new Response(JSON.stringify(null), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }

      if (urlStr.includes('/rest/v1/wineries') && method === 'PATCH') {
        const parsed = parseJsonBody(init?.body);
        if (isRecord(parsed)) {
          patchCalls.push({ url: urlStr, body: parsed });
        }
        return Promise.resolve(
          new Response(JSON.stringify(null), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }

      if (urlStr.includes('/rest/v1/wineries') && method === 'GET') {
        wineryGetCount++;
        const payload = wineryGetCount === 1
          ? config.initialWinery
          : mergeDefinedEntries(config.initialWinery, lastUpsertedWinery, config.dbId);
        return Promise.resolve(
          new Response(JSON.stringify(payload), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }

      return Promise.reject(new Error(`Unhandled fetch to ${method} ${urlStr}`));
    },
  );

  return {
    fetchStub,
    getPlacesCallCount: () => placesCallCount,
    getGeminiCallCount: () => geminiCallCount,
    placesUrls,
    rpcPayloads,
    patchCalls,
    visitsUrls,
    geminiPrompts,
  };
}

function buildFreshEnrichedWinery(overrides?: Record<string, unknown>): Record<string, unknown> {
  return {
    enrichment_tier: 'enriched',
    reviews: [],
    user_rating_count: 120,
    google_rating: 4.6,
    generative_summary: { overview: { text: 'Estate dry Riesling producer.' } },
    primary_photo_reference: 'places/ChIJfresh/photos/photo_1',
    last_enriched_at: isoDaysAgo(5),
    ...(overrides ?? {}),
  };
}

function buildDetailsRequest(placeId: string): Request {
  return new Request('https://test.com', {
    method: 'POST',
    headers: { Authorization: 'Bearer test-jwt-token' },
    body: JSON.stringify({ placeId }),
  });
}

function buildEnrichmentEnv(): ReturnType<typeof mockDenoEnv> {
  return mockDenoEnv({
    GEMINI_API_KEY: 'AQ.test-key-mock-12345',
    GOOGLE_MAPS_API_KEY: 'AIzaSyDtRMuqE7KeLC_mock',
    SUPABASE_URL: 'https://test.supabase.co',
    SUPABASE_SERVICE_ROLE_KEY: 'test-role-key',
  });
}

Deno.test('shouldEnrich - auto-heals fresh enriched wineries with null or empty opening_hours when status is not unlisted', () => {
  const candidates: Array<Record<string, unknown>> = [
    { opening_hours: null, opening_hours_status: null },
    { opening_hours: null },
    { opening_hours: {}, opening_hours_status: null },
    { opening_hours: { open_now: true }, opening_hours_status: null },
    {
      opening_hours: { open_now: true, periods: [], weekday_text: [], weekdayDescriptions: [] },
      opening_hours_status: null,
    },
    { opening_hours: { open_now: true }, opening_hours_status: 'available' },
  ];

  for (const overrides of candidates) {
    assertEquals(shouldEnrich(buildFreshEnrichedWinery(overrides)), true);
  }
});

Deno.test('shouldEnrich - respects freshness for confirmed unlisted wineries and re-checks when stale (> 30 days)', () => {
  const freshUnlisted = buildFreshEnrichedWinery({
    opening_hours: null,
    opening_hours_status: 'unlisted',
    last_enriched_at: isoDaysAgo(5),
  });
  assertEquals(shouldEnrich(freshUnlisted), false);

  const staleUnlisted = buildFreshEnrichedWinery({
    opening_hours: null,
    opening_hours_status: 'unlisted',
    last_enriched_at: isoDaysAgo(35),
  });
  assertEquals(shouldEnrich(staleUnlisted), true);
});

Deno.test('shouldEnrich - preserves freshness for legacy valid opening_hours rows even when opening_hours_status is null', () => {
  const validRows: Array<Record<string, unknown>> = [
    {
      opening_hours: { periods: [{ open: { day: 0, hour: 0, minute: 0 } }] },
      opening_hours_status: null,
    },
    {
      opening_hours: { weekday_text: ['Monday: 10:00 AM – 5:00 PM'] },
      opening_hours_status: null,
    },
    {
      opening_hours: { weekdayDescriptions: ['Monday: 10:00 AM – 5:00 PM'] },
      opening_hours_status: null,
    },
    {
      opening_hours: { weekdayDescriptions: ['Monday: 10:00 AM – 5:00 PM'] },
      opening_hours_status: 'available',
    },
  ];

  for (const overrides of validRows) {
    assertEquals(shouldEnrich(buildFreshEnrichedWinery(overrides)), false);
  }
});

Deno.test('get-winery-details - path (a) fresh auto-heal with valid generative_summary and valid Google hours skips Gemini', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();
  const existingSummary = { overview: { text: 'Existing valid lakeside summary.' } };
  const existingVibeTags = ['Riesling Specialist', 'Lake View'];
  const existingVarietals = [{ name: 'Dry Riesling', sweetness: 2, body: 3 }];
  const googleOpeningHours = {
    periods: [
      {
        open: { day: 5, hour: 10, minute: 0 },
        close: { day: 5, hour: 17, minute: 0 },
      },
    ],
    weekdayDescriptions: ['Friday: 10:00 AM – 5:00 PM'],
  };

  const router = createWineryDetailsRouter({
    dbId: 401,
    initialWinery: {
      id: 401,
      google_place_id: 'ChIJ_autoheal_avail',
      name: 'Auto-Heal Available Winery',
      address: '100 Lake Rd, Geneva, NY 14456',
      enrichment_tier: 'enriched',
      last_enriched_at: isoDaysAgo(5),
      opening_hours: null,
      opening_hours_status: null,
      reviews: [],
      google_rating: 4.7,
      user_rating_count: 210,
      primary_photo_reference: 'places/ChIJ_autoheal_avail/photos/p1',
      generative_summary: existingSummary,
      vibe_tags: existingVibeTags,
      varietals: existingVarietals,
    },
    googlePlace: {
      id: 'ChIJ_autoheal_avail',
      displayName: { text: 'Auto-Heal Available Winery' },
      formattedAddress: '100 Lake Rd, Geneva, NY 14456',
      location: { latitude: 42.75, longitude: -76.95 },
      rating: 4.7,
      userRatingCount: 210,
      regularOpeningHours: googleOpeningHours,
      photos: [{ name: 'places/ChIJ_autoheal_avail/photos/p1' }],
    },
    geminiHandler: () => Promise.resolve(buildGeminiErrorResponse(500, 'Gemini must not be called')),
  });

  try {
    const res = await handler(buildDetailsRequest('ChIJ_autoheal_avail'));
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(router.getPlacesCallCount(), 1);
    assertEquals(router.getGeminiCallCount(), 0);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
    assertEquals(router.patchCalls.length, 0);
    assertEquals(router.rpcPayloads.length, 1);

    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, googleOpeningHours);
    assertEquals(upserted.opening_hours_status, 'available');
    assertEquals(upserted.generative_summary, existingSummary);
    assertEquals(upserted.vibe_tags, existingVibeTags);
    assertEquals(upserted.varietals, existingVarietals);
    assertEquals(typeof upserted.last_enriched_at, 'string');
    if (typeof upserted.last_enriched_at === 'string') {
      assertEquals(Number.isNaN(Date.parse(upserted.last_enriched_at)), false);
    }

    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.opening_hours, googleOpeningHours);
    assertEquals(data.opening_hours_status, 'available');
    assertEquals('ai_enrichment_pending' in data, false);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - path (a) fresh auto-heal with valid generative_summary and absent Google hours persists unlisted without invoking Gemini', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();
  const existingSummary = { overview: { text: 'Existing valid lakeside summary.' } };
  const existingVibeTags = ['Riesling Specialist', 'Lake View'];
  const existingVarietals = [{ name: 'Dry Riesling', sweetness: 2, body: 3 }];

  const router = createWineryDetailsRouter({
    dbId: 402,
    initialWinery: {
      id: 402,
      google_place_id: 'ChIJ_autoheal_unlisted',
      name: 'Auto-Heal Unlisted Winery',
      address: '200 Lake Rd, Geneva, NY 14456',
      enrichment_tier: 'enriched',
      last_enriched_at: isoDaysAgo(5),
      opening_hours: null,
      opening_hours_status: null,
      reviews: [],
      google_rating: 4.7,
      user_rating_count: 210,
      primary_photo_reference: 'places/ChIJ_autoheal_unlisted/photos/p1',
      generative_summary: existingSummary,
      vibe_tags: existingVibeTags,
      varietals: existingVarietals,
    },
    googlePlace: {
      id: 'ChIJ_autoheal_unlisted',
      displayName: { text: 'Auto-Heal Unlisted Winery' },
      formattedAddress: '200 Lake Rd, Geneva, NY 14456',
      location: { latitude: 42.76, longitude: -76.96 },
      rating: 4.7,
      userRatingCount: 210,
      photos: [{ name: 'places/ChIJ_autoheal_unlisted/photos/p1' }],
    },
    geminiHandler: () => Promise.resolve(buildGeminiErrorResponse(500, 'Gemini must not be called')),
  });

  try {
    const res = await handler(buildDetailsRequest('ChIJ_autoheal_unlisted'));
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(router.getPlacesCallCount(), 1);
    assertEquals(router.getGeminiCallCount(), 0);
    assertEquals(edgeRuntime.pendingTasks.length, 0);
    assertEquals(router.patchCalls.length, 0);
    assertEquals(router.rpcPayloads.length, 1);

    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, null);
    assertEquals(upserted.opening_hours_status, 'unlisted');
    assertEquals(upserted.generative_summary, existingSummary);
    assertEquals(upserted.vibe_tags, existingVibeTags);
    assertEquals(upserted.varietals, existingVarietals);
    assertEquals(typeof upserted.last_enriched_at, 'string');
    if (typeof upserted.last_enriched_at === 'string') {
      assertEquals(Number.isNaN(Date.parse(upserted.last_enriched_at)), false);
    }

    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.opening_hours, null);
    assertEquals(data.opening_hours_status, 'unlisted');
    assertEquals('ai_enrichment_pending' in data, false);
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - path (b) missing generative_summary returns HTTP 200 with ai_enrichment_pending before deferred Gemini resolves, then applies targeted PATCH', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();
  const deferredGemini = createDeferred<Response>();
  const googleOpeningHours = {
    periods: [
      {
        open: { day: 6, hour: 11, minute: 0 },
        close: { day: 6, hour: 18, minute: 0 },
      },
    ],
    weekdayDescriptions: ['Saturday: 11:00 AM – 6:00 PM'],
  };

  const router = createWineryDetailsRouter({
    dbId: 403,
    initialWinery: null,
    googlePlace: {
      id: 'ChIJ_missing_ai_ok',
      displayName: { text: 'Missing AI Success Winery' },
      formattedAddress: '300 Vineyard Ln, Watkins Glen, NY 14891',
      location: { latitude: 42.38, longitude: -76.87 },
      rating: 4.6,
      userRatingCount: 185,
      regularOpeningHours: googleOpeningHours,
      photos: [{ name: 'places/ChIJ_missing_ai_ok/photos/p1' }],
    },
    geminiHandler: () => deferredGemini.promise,
  });

  const responsePromise = handler(buildDetailsRequest('ChIJ_missing_ai_ok'));
  try {
    const outcome = await awaitNonBlockingResponse(responsePromise, 200);
    assertEquals(outcome.timedOut, false, 'handler must return before deferred Gemini resolves');
    if (outcome.timedOut) return;

    const res = outcome.response;
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.id, 'ChIJ_missing_ai_ok');
    assertEquals(data.dbId, 403);
    assertEquals(data.opening_hours, googleOpeningHours);
    assertEquals(data.opening_hours_status, 'available');
    assertEquals(data.last_enriched_at, null);
    assertEquals(data.ai_enrichment_pending, true);

    assertEquals(router.rpcPayloads.length, 1);
    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, googleOpeningHours);
    assertEquals(upserted.opening_hours_status, 'available');
    assertEquals(upserted.last_enriched_at, null);
    assertEquals('ai_enrichment_pending' in upserted, false);

    assertEquals(edgeRuntime.pendingTasks.length, 1);
    assertEquals(router.patchCalls.length, 0);

    deferredGemini.resolve(
      buildGeminiSuccessResponse({
        summary: 'Bright dry Riesling estate.',
        vibe_tags: ['Riesling Specialist', 'Lake View'],
        varietals: [{ name: 'Dry Riesling', sweetness: 2, body: 3 }],
      }),
    );
    await edgeRuntime.flush();

    assertEquals(router.patchCalls.length, 1);
    assertEquals(router.rpcPayloads.length, 1);

    const patchCall = router.patchCalls[0];
    assertEquals(patchCall.url.includes('/rest/v1/wineries'), true);
    assertEquals(patchCall.url.includes('google_place_id=eq.ChIJ_missing_ai_ok'), true);
    assertEquals(patchCall.body.generative_summary, {
      overview: { text: 'Bright dry Riesling estate.' },
    });
    assertEquals(patchCall.body.vibe_tags, ['Riesling Specialist', 'Lake View']);
    assertEquals(patchCall.body.varietals, [{ name: 'Dry Riesling', sweetness: 2, body: 3 }]);
    assertEquals(typeof patchCall.body.last_enriched_at, 'string');
    if (typeof patchCall.body.last_enriched_at === 'string') {
      assertEquals(Number.isNaN(Date.parse(patchCall.body.last_enriched_at)), false);
    }

    assertEquals('opening_hours' in patchCall.body, false);
    assertEquals('opening_hours_status' in patchCall.body, false);
    assertEquals('reviews' in patchCall.body, false);
    assertEquals('google_rating' in patchCall.body, false);
    assertEquals('enrichment_tier' in patchCall.body, false);
  } finally {
    if (!deferredGemini.isSettled()) {
      deferredGemini.resolve(
        buildGeminiSuccessResponse({
          summary: 'Cleanup summary.',
          vibe_tags: ['Cleanup'],
          varietals: [{ name: 'Dry Riesling', sweetness: 2, body: 3 }],
        }),
      );
    }
    await Promise.allSettled([responsePromise, ...edgeRuntime.pendingTasks]);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - path (b) missing generative_summary on Gemini failure leaves last_enriched_at null, writes no fallback boilerplate, and filters private/opted-out reviews', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();

  const router = createWineryDetailsRouter({
    dbId: 404,
    initialWinery: {
      id: 404,
      google_place_id: 'ChIJ_missing_ai_fail',
      name: 'Missing AI Failure Winery',
      address: '400 Ridge Rd, Penn Yan, NY 14527',
      enrichment_tier: 'enriched',
      last_enriched_at: null,
      generative_summary: null,
      opening_hours: null,
      opening_hours_status: null,
    },
    googlePlace: {
      id: 'ChIJ_missing_ai_fail',
      displayName: { text: 'Missing AI Failure Winery' },
      formattedAddress: '400 Ridge Rd, Penn Yan, NY 14527',
      location: { latitude: 42.66, longitude: -77.05 },
      rating: 4.5,
      userRatingCount: 75,
      photos: [{ name: 'places/ChIJ_missing_ai_fail/photos/p1' }],
    },
    visits: [
      {
        user_review: 'Public opted-in review: crisp dry Riesling',
        is_private: false,
        ai_enabled: true,
        profiles: { ai_enabled: true },
      },
      {
        user_review: 'Secret private note: corked bottle',
        is_private: true,
        ai_enabled: true,
        profiles: { ai_enabled: true },
      },
      {
        user_review: 'Opted-out review: nice sunset patio',
        is_private: false,
        ai_enabled: false,
        profiles: { ai_enabled: false },
      },
    ],
    geminiHandler: () => Promise.resolve(buildGeminiErrorResponse(500, 'Gemini server error')),
  });

  const responsePromise = handler(buildDetailsRequest('ChIJ_missing_ai_fail'));
  try {
    const outcome = await awaitNonBlockingResponse(responsePromise, 200);
    assertEquals(outcome.timedOut, false, 'handler must not block on failing Gemini call');
    if (outcome.timedOut) return;

    const res = outcome.response;
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.opening_hours, null);
    assertEquals(data.opening_hours_status, 'unlisted');
    assertEquals(data.last_enriched_at, null);
    assertEquals(data.ai_enrichment_pending, true);

    assertEquals(router.rpcPayloads.length, 1);
    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, null);
    assertEquals(upserted.opening_hours_status, 'unlisted');
    assertEquals(upserted.last_enriched_at, null);
    assertEquals(
      upserted.generative_summary === null || upserted.generative_summary === undefined,
      true,
    );
    assertEquals('ai_enrichment_pending' in upserted, false);

    assertEquals(edgeRuntime.pendingTasks.length, 1);
    await edgeRuntime.flush();

    assertEquals(router.patchCalls.length, 0);
    assertEquals(router.rpcPayloads.length, 1);

    assertEquals(router.visitsUrls.length >= 1, true);
    assertEquals(router.visitsUrls[0].includes('is_private=eq.false'), true);
    assertEquals(router.visitsUrls[0].includes('ai_enabled'), true);
    assertEquals(router.geminiPrompts.length >= 1, true);
    assertEquals(
      router.geminiPrompts[0].includes('Public opted-in review: crisp dry Riesling'),
      true,
    );
    assertEquals(
      router.geminiPrompts[0].includes('Secret private note: corked bottle'),
      false,
    );
    assertEquals(
      router.geminiPrompts[0].includes('Opted-out review: nice sunset patio'),
      false,
    );
  } finally {
    await Promise.allSettled([responsePromise, ...edgeRuntime.pendingTasks]);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - path (c) stale refresh with existing valid generative_summary stamps last_enriched_at immediately and updates AI fields via targeted PATCH', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();
  const deferredGemini = createDeferred<Response>();
  const staleTimestamp = isoDaysAgo(45);
  const existingSummary = { overview: { text: 'Existing stale genuine summary.' } };
  const updatedGoogleHours = {
    periods: [
      {
        open: { day: 1, hour: 10, minute: 0 },
        close: { day: 1, hour: 18, minute: 0 },
      },
    ],
    weekdayDescriptions: ['Monday: 10:00 AM – 6:00 PM'],
  };

  const router = createWineryDetailsRouter({
    dbId: 405,
    initialWinery: {
      id: 405,
      google_place_id: 'ChIJ_stale_ok',
      name: 'Stale Refresh Success Winery',
      address: '500 East Lake Rd, Romulus, NY 14541',
      enrichment_tier: 'enriched',
      last_enriched_at: staleTimestamp,
      opening_hours: { weekdayDescriptions: ['Monday: 11:00 AM – 4:00 PM'] },
      opening_hours_status: 'available',
      reviews: [],
      google_rating: 4.4,
      user_rating_count: 90,
      primary_photo_reference: 'places/ChIJ_stale_ok/photos/old',
      generative_summary: existingSummary,
      vibe_tags: ['Existing Tag'],
      varietals: [{ name: 'Chardonnay', sweetness: 2, body: 5 }],
    },
    googlePlace: {
      id: 'ChIJ_stale_ok',
      displayName: { text: 'Stale Refresh Success Winery' },
      formattedAddress: '500 East Lake Rd, Romulus, NY 14541',
      location: { latitude: 42.73, longitude: -76.89 },
      rating: 4.8,
      userRatingCount: 140,
      regularOpeningHours: updatedGoogleHours,
      photos: [{ name: 'places/ChIJ_stale_ok/photos/new' }],
    },
    geminiHandler: () => deferredGemini.promise,
  });

  const responsePromise = handler(buildDetailsRequest('ChIJ_stale_ok'));
  try {
    const outcome = await awaitNonBlockingResponse(responsePromise, 200);
    assertEquals(outcome.timedOut, false, 'handler must return before deferred Gemini resolves');
    if (outcome.timedOut) return;

    const res = outcome.response;
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.ai_enrichment_pending, true);
    assertEquals(data.opening_hours, updatedGoogleHours);
    assertEquals(data.opening_hours_status, 'available');
    assertEquals(data.generative_summary, existingSummary);

    assertEquals(router.rpcPayloads.length, 1);
    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, updatedGoogleHours);
    assertEquals(upserted.opening_hours_status, 'available');
    assertEquals(upserted.generative_summary, existingSummary);
    assertEquals(typeof upserted.last_enriched_at, 'string');
    if (typeof upserted.last_enriched_at === 'string') {
      assertEquals(Date.parse(upserted.last_enriched_at) > Date.parse(staleTimestamp), true);
    }
    assertEquals('ai_enrichment_pending' in upserted, false);

    assertEquals(edgeRuntime.pendingTasks.length, 1);
    assertEquals(router.patchCalls.length, 0);

    deferredGemini.resolve(
      buildGeminiSuccessResponse({
        summary: 'Refreshed 2026 vineyard overview.',
        vibe_tags: ['Sunset Views', 'Dry Riesling'],
        varietals: [{ name: 'Cabernet Franc', sweetness: 1, body: 6 }],
      }),
    );
    await edgeRuntime.flush();

    assertEquals(router.patchCalls.length, 1);
    assertEquals(router.rpcPayloads.length, 1);

    const patchCall = router.patchCalls[0];
    assertEquals(patchCall.url.includes('/rest/v1/wineries'), true);
    assertEquals(patchCall.url.includes('google_place_id=eq.ChIJ_stale_ok'), true);
    assertEquals(patchCall.body.generative_summary, {
      overview: { text: 'Refreshed 2026 vineyard overview.' },
    });
    assertEquals(patchCall.body.vibe_tags, ['Sunset Views', 'Dry Riesling']);
    assertEquals(patchCall.body.varietals, [{ name: 'Cabernet Franc', sweetness: 1, body: 6 }]);

    assertEquals('opening_hours' in patchCall.body, false);
    assertEquals('opening_hours_status' in patchCall.body, false);
    assertEquals('reviews' in patchCall.body, false);
    assertEquals('enrichment_tier' in patchCall.body, false);
  } finally {
    if (!deferredGemini.isSettled()) {
      deferredGemini.resolve(
        buildGeminiSuccessResponse({
          summary: 'Cleanup summary.',
          vibe_tags: ['Cleanup'],
          varietals: [{ name: 'Cabernet Franc', sweetness: 1, body: 6 }],
        }),
      );
    }
    await Promise.allSettled([responsePromise, ...edgeRuntime.pendingTasks]);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - path (c) stale refresh on Gemini failure preserves existing generative_summary and keeps last_enriched_at stamped without rollback', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();
  const staleTimestamp = isoDaysAgo(45);
  const existingSummary = { overview: { text: 'Existing genuine summary to preserve.' } };
  const freshGoogleHours = {
    periods: [
      {
        open: { day: 3, hour: 10, minute: 0 },
        close: { day: 3, hour: 17, minute: 0 },
      },
    ],
    weekdayDescriptions: ['Wednesday: 10:00 AM – 5:00 PM'],
  };

  const router = createWineryDetailsRouter({
    dbId: 406,
    initialWinery: {
      id: 406,
      google_place_id: 'ChIJ_stale_fail',
      name: 'Stale Refresh Failure Winery',
      address: '600 West Lake Rd, Hammondsport, NY 14840',
      enrichment_tier: 'enriched',
      last_enriched_at: staleTimestamp,
      opening_hours: null,
      opening_hours_status: null,
      reviews: [],
      google_rating: 4.5,
      user_rating_count: 100,
      primary_photo_reference: 'places/ChIJ_stale_fail/photos/old',
      generative_summary: existingSummary,
      vibe_tags: ['Historic Estate'],
      varietals: [{ name: 'Cabernet Franc', sweetness: 1, body: 6 }],
    },
    googlePlace: {
      id: 'ChIJ_stale_fail',
      displayName: { text: 'Stale Refresh Failure Winery' },
      formattedAddress: '600 West Lake Rd, Hammondsport, NY 14840',
      location: { latitude: 42.42, longitude: -77.21 },
      rating: 4.5,
      userRatingCount: 100,
      regularOpeningHours: freshGoogleHours,
      photos: [{ name: 'places/ChIJ_stale_fail/photos/new' }],
    },
    geminiHandler: () => Promise.resolve(buildGeminiErrorResponse(500, 'Gemini outage')),
  });

  const responsePromise = handler(buildDetailsRequest('ChIJ_stale_fail'));
  try {
    const outcome = await awaitNonBlockingResponse(responsePromise, 200);
    assertEquals(outcome.timedOut, false, 'handler must not block on failing Gemini call');
    if (outcome.timedOut) return;

    const res = outcome.response;
    const data: unknown = await res.json();

    assertEquals(res.status, 200);
    assertEquals(isRecord(data), true);
    if (!isRecord(data)) return;
    assertEquals(data.ai_enrichment_pending, true);
    assertEquals(data.opening_hours, freshGoogleHours);
    assertEquals(data.opening_hours_status, 'available');
    assertEquals(data.generative_summary, existingSummary);

    assertEquals(router.rpcPayloads.length, 1);
    const upserted = router.rpcPayloads[0];
    assertEquals(upserted.opening_hours, freshGoogleHours);
    assertEquals(upserted.opening_hours_status, 'available');
    assertEquals(upserted.generative_summary, existingSummary);
    assertEquals(typeof upserted.last_enriched_at, 'string');
    if (typeof upserted.last_enriched_at === 'string') {
      assertEquals(Date.parse(upserted.last_enriched_at) > Date.parse(staleTimestamp), true);
    }

    assertEquals(edgeRuntime.pendingTasks.length, 1);
    await edgeRuntime.flush();

    assertEquals(router.patchCalls.length, 0);
    assertEquals(router.rpcPayloads.length, 1);
  } finally {
    await Promise.allSettled([responsePromise, ...edgeRuntime.pendingTasks]);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - filters non-string vibe_tags before background PostgREST PATCH', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();

  const router = createWineryDetailsRouter({
    dbId: 407,
    initialWinery: null,
    googlePlace: {
      id: 'ChIJ_vibe_sanitize',
      displayName: { text: 'Sanitized Tags Winery' },
      formattedAddress: '700 Vineyard Rd, Geneva, NY 14456',
      location: { latitude: 42.81, longitude: -76.98 },
      rating: 4.6,
      userRatingCount: 55,
      photos: [{ name: 'places/ChIJ_vibe_sanitize/photos/p1' }],
    },
    geminiHandler: () =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            candidates: [
              {
                content: {
                  parts: [
                    {
                      text: JSON.stringify({
                        summary: 'Crisp lakeside Riesling tasting room.',
                        vibe_tags: ['Riesling Specialist', null, 42, { tag: 'Invalid' }, 'Lake View'],
                        varietals: [{ name: 'Dry Riesling', sweetness: 2, body: 3 }],
                      }),
                    },
                  ],
                },
              },
            ],
          }),
          {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          },
        ),
      ),
  });

  try {
    const res = await handler(buildDetailsRequest('ChIJ_vibe_sanitize'));
    assertEquals(res.status, 200);

    await edgeRuntime.flush();

    assertEquals(router.patchCalls.length, 1);
    assertEquals(router.patchCalls[0].body.vibe_tags, ['Riesling Specialist', 'Lake View']);
    assertEquals(router.patchCalls[0].body.generative_summary, {
      overview: { text: 'Crisp lakeside Riesling tasting room.' },
    });
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});

Deno.test('get-winery-details - rejects whitespace-only placeId and trims + URL-encodes placeId for Google Places request', async () => {
  const edgeRuntime = installEdgeRuntimeStub();
  const envStub = buildEnrichmentEnv();

  const router = createWineryDetailsRouter({
    dbId: 408,
    initialWinery: null,
    googlePlace: {
      id: 'ChIJ_encoded/test?foo=1#bar',
      displayName: { text: 'Encoded Place Winery' },
      formattedAddress: '800 Lake Rd, Geneva, NY 14456',
      location: { latitude: 42.82, longitude: -76.99 },
      rating: 4.5,
      userRatingCount: 40,
      photos: [{ name: 'places/ChIJ_encoded/photos/p1' }],
    },
    geminiHandler: () =>
      Promise.resolve(
        buildGeminiSuccessResponse({
          summary: 'Summary for encoded place.',
          vibe_tags: ['Lake View'],
          varietals: [{ name: 'Riesling', sweetness: 2, body: 3 }],
        }),
      ),
  });

  try {
    const blankRes = await handler(buildDetailsRequest('   '));
    const blankBody: unknown = await blankRes.json();
    assertEquals(blankRes.status, 400);
    assertEquals(isRecord(blankBody) ? blankBody.error : undefined, 'placeId is required');
    assertEquals(router.getPlacesCallCount(), 0);

    const encodedRes = await handler(buildDetailsRequest('  ChIJ_encoded/test?foo=1#bar  '));
    assertEquals(encodedRes.status, 200);
    await edgeRuntime.flush();

    assertEquals(router.placesUrls.length, 1);
    assertEquals(
      router.placesUrls[0],
      'https://places.googleapis.com/v1/places/ChIJ_encoded%2Ftest%3Ffoo%3D1%23bar',
    );
  } finally {
    await Promise.allSettled(edgeRuntime.pendingTasks);
    edgeRuntime.restore();
    envStub.restore();
    router.fetchStub.restore();
  }
});


