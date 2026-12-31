import { createClient } from 'npm:@supabase/supabase-js@2';
import { ENRICHMENT_FIELD_MASK } from '../_shared/google-maps.ts';
import { hasValidGenerativeSummary, isStale, shouldEnrich } from '../_shared/enrichment.ts';
import { normalizeGooglePlaceV1, type GooglePlaceInput, type NormalizedWinery } from '../_shared/normalization.ts';
import { generateGeminiSummary } from '../_shared/gemini.ts';

const corsHeaders = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type, x-skip-sw-interception',
};

function createServiceSupabaseClient() {
  return createClient(
    Deno.env.get('SUPABASE_URL') ?? '',
    Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '',
  );
}

type ServiceSupabaseClient = ReturnType<typeof createServiceSupabaseClient>;

interface EdgeRuntimeLike {
  waitUntil: (promise: Promise<unknown>) => void;
}

interface BackgroundGeminiParams {
  supabaseClient: ServiceSupabaseClient;
  placeId: string;
  existingWineryId: number | string | null;
  wineryName: string;
  wineryAddress: string;
  googleReviews: Array<{ text: string }>;
  stampLastEnrichedAt: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isEdgeRuntimeLike(value: unknown): value is EdgeRuntimeLike {
  return isRecord(value) && typeof value.waitUntil === 'function';
}

function isGooglePlaceInput(value: unknown): value is GooglePlaceInput {
  return isRecord(value) && typeof value.id === 'string';
}

function normalizeExistingGenerativeSummary(summary: unknown): { overview: { text: string } } | null {
  if (typeof summary === 'string') {
    const trimmed = summary.trim();
    return trimmed.length > 0 ? { overview: { text: trimmed } } : null;
  }
  if (!isRecord(summary)) {
    return null;
  }
  if (isRecord(summary.overview) && typeof summary.overview.text === 'string') {
    const trimmed = summary.overview.text.trim();
    return trimmed.length > 0 ? { overview: { text: trimmed } } : null;
  }
  if (typeof summary.text === 'string') {
    const trimmed = summary.text.trim();
    return trimmed.length > 0 ? { overview: { text: trimmed } } : null;
  }
  return null;
}

function extractStringArray(value: unknown): string[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const strings = value.filter((item): item is string => typeof item === 'string');
  return strings.length > 0 ? strings : null;
}

function preserveExistingAiFields(
  wineryData: NormalizedWinery,
  existingRecord: Record<string, unknown>,
  existingSummary: { overview: { text: string } },
): void {
  wineryData.generative_summary = existingSummary;
  const existingVibeTags = extractStringArray(existingRecord.vibe_tags);
  if (existingVibeTags !== null) {
    wineryData.vibe_tags = existingVibeTags;
  }
  if (existingRecord.varietals !== null && existingRecord.varietals !== undefined) {
    wineryData.varietals = existingRecord.varietals;
  }
}

function extractConsentedAppReviews(visits: unknown): Array<{ user_review: string }> {
  if (!Array.isArray(visits)) {
    return [];
  }

  const consented: Array<{ user_review: string }> = [];
  for (const row of visits) {
    if (!isRecord(row) || row.is_private === true) {
      continue;
    }
    let aiEnabled: unknown = undefined;
    if (isRecord(row.profiles) && row.profiles.ai_enabled !== undefined && row.profiles.ai_enabled !== null) {
      aiEnabled = row.profiles.ai_enabled;
    } else if (
      Array.isArray(row.profiles) &&
      row.profiles.length > 0 &&
      isRecord(row.profiles[0]) &&
      row.profiles[0].ai_enabled !== undefined &&
      row.profiles[0].ai_enabled !== null
    ) {
      aiEnabled = row.profiles[0].ai_enabled;
    } else {
      aiEnabled = row.ai_enabled;
    }
    if (aiEnabled !== true) {
      continue;
    }
    consented.push({ user_review: typeof row.user_review === 'string' ? row.user_review : '' });
  }
  return consented;
}

async function fetchConsentedAppReviews(
  supabaseClient: ServiceSupabaseClient,
  wineryId: number | string | null,
): Promise<Array<{ user_review: string }>> {
  if (wineryId === null) {
    return [];
  }

  const { data: visits } = await supabaseClient
    .from('visits')
    .select('user_review, is_private, profiles!inner(ai_enabled)')
    .eq('winery_id', wineryId)
    .eq('is_private', false)
    .eq('profiles.ai_enabled', true)
    .not('user_review', 'is', null);

  return extractConsentedAppReviews(visits);
}

function scheduleBackgroundTask(task: Promise<unknown>): void {
  const guardedTask = task.catch((err: unknown) => {
    console.error('[get-winery-details] Unhandled background enrichment error:', err);
  });

  const runtime: unknown = Reflect.get(globalThis, 'EdgeRuntime');
  if (isEdgeRuntimeLike(runtime)) {
    runtime.waitUntil(guardedTask);
    return;
  }

  void guardedTask;
}

async function runBackgroundGeminiEnrichment(params: BackgroundGeminiParams): Promise<void> {
  const {
    supabaseClient,
    placeId,
    existingWineryId,
    wineryName,
    wineryAddress,
    googleReviews,
    stampLastEnrichedAt,
  } = params;

  const appReviews = await fetchConsentedAppReviews(supabaseClient, existingWineryId);

  const geminiResult = await generateGeminiSummary(
    wineryName,
    wineryAddress,
    googleReviews,
    appReviews,
  );

  const isGeminiSuccess = Boolean(
    geminiResult.generative_summary && !geminiResult.error && !geminiResult.is_fallback,
  );

  if (!isGeminiSuccess) {
    console.warn(`[get-winery-details] Gemini enrichment failed for "${wineryName}" (${placeId}):`, {
      error: geminiResult.error,
      errorDetails: geminiResult.errorDetails,
    });
    return;
  }

  const patchPayload: Record<string, unknown> = {
    generative_summary: geminiResult.generative_summary,
  };
  const sanitizedVibeTags = extractStringArray(geminiResult.vibe_tags);
  if (sanitizedVibeTags !== null) {
    patchPayload.vibe_tags = sanitizedVibeTags;
  }
  if (geminiResult.varietals.length > 0) {
    patchPayload.varietals = geminiResult.varietals;
  }
  if (stampLastEnrichedAt) {
    patchPayload.last_enriched_at = new Date().toISOString();
  }

  const { error: updateError } = await supabaseClient
    .from('wineries')
    .update(patchPayload)
    .eq('google_place_id', placeId);

  if (updateError) {
    console.error(`[get-winery-details] Failed to persist background AI enrichment for ${placeId}:`, updateError);
  }
}

export const handler = async (req: Request): Promise<Response> => {
  if (req.method === 'OPTIONS') {
    return new Response('ok', { headers: corsHeaders });
  }

  const authHeader = req.headers.get('Authorization');
  if (!authHeader || !authHeader.startsWith('Bearer ')) {
    return new Response(JSON.stringify({ error: 'Unauthorized: Missing authorization header' }), {
      status: 401,
      headers: { ...corsHeaders, 'Content-Type': 'application/json' },
    });
  }

  const token = authHeader.replace(/^Bearer\s+/i, '').trim();
  if (!token) {
    return new Response(JSON.stringify({ error: 'Unauthorized: Missing authorization header' }), {
      status: 401,
      headers: { ...corsHeaders, 'Content-Type': 'application/json' },
    });
  }

  const authClient = createClient(
    Deno.env.get('SUPABASE_URL') ?? '',
    Deno.env.get('SUPABASE_ANON_KEY') ?? Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? '',
    { global: { headers: { Authorization: authHeader } } }
  );

  const { data: { user }, error: authError } = await authClient.auth.getUser(token);
  if (authError || !user) {
    return new Response(JSON.stringify({ error: 'Unauthorized: Invalid or expired token' }), {
      status: 401,
      headers: { ...corsHeaders, 'Content-Type': 'application/json' },
    });
  }

  try {
    const supabaseClient = createServiceSupabaseClient();

    const requestBody: unknown = await req.json();
    const placeId = isRecord(requestBody) && typeof requestBody.placeId === 'string'
      ? requestBody.placeId.trim()
      : '';
    if (!placeId) throw new Error('placeId is required');

    // 1. Check Cache
    const { data: winery, error: selectError } = await supabaseClient
      .from('wineries')
      .select('*')
      .eq('google_place_id', placeId)
      .single();

    if (selectError && selectError.code !== 'PGRST116') throw selectError;

    const existingWinery: unknown = winery;
    const needsEnrichment = shouldEnrich(existingWinery);

    if (!needsEnrichment && isRecord(existingWinery)) {
      return new Response(
        JSON.stringify({
          ...existingWinery,
          id: existingWinery.google_place_id,
          dbId: Number(existingWinery.id),
        }),
        { headers: { ...corsHeaders, 'Content-Type': 'application/json' } },
      );
    }

    // 2. Fetch from Google V1 Places API
    const apiKey = Deno.env.get('GOOGLE_MAPS_API_KEY');
    if (!apiKey) {
      throw new Error('Missing GOOGLE_MAPS_API_KEY');
    }

    const response = await fetch(`https://places.googleapis.com/v1/places/${encodeURIComponent(placeId)}`, {
      method: 'GET',
      headers: {
        'X-Goog-Api-Key': apiKey,
        'X-Goog-FieldMask': ENRICHMENT_FIELD_MASK.replace(/places\./g, ''), // GET /places/{id} doesn't use 'places.' prefix in mask
      },
    });

    if (!response.ok) {
      const errorText = await response.text();
      throw new Error(`Google Places API error (${response.status}): ${errorText}`);
    }

    const placeJson: unknown = await response.json();
    if (isRecord(placeJson) && isRecord(placeJson.error) && typeof placeJson.error.message === 'string') {
      throw new Error(placeJson.error.message);
    }
    if (!isGooglePlaceInput(placeJson)) {
      throw new Error('Invalid Google Places API response payload');
    }

    // 3. Normalize place data
    const wineryData = normalizeGooglePlaceV1(placeJson, 'enriched');

    // 4. Classify into mutually exclusive enrichment path (ADR-0015)
    const existingRecord = isRecord(existingWinery) ? existingWinery : null;
    const existingSummary = existingRecord
      ? normalizeExistingGenerativeSummary(existingRecord.generative_summary)
      : null;
    const existingLastEnrichedAt = existingRecord && typeof existingRecord.last_enriched_at === 'string'
      ? existingRecord.last_enriched_at
      : null;
    const isExistingFresh = !isStale(existingLastEnrichedAt);
    const existingWineryId = existingRecord && (typeof existingRecord.id === 'number' || typeof existingRecord.id === 'string')
      ? existingRecord.id
      : null;

    let shouldDispatchBackgroundAi = false;
    let stampLastEnrichedAtInBackground = false;

    if (existingRecord !== null && existingSummary !== null && isExistingFresh) {
      // Path (a): Fresh (< 30d) auto-heal with existing valid generative_summary — skip Gemini
      preserveExistingAiFields(wineryData, existingRecord, existingSummary);
      wineryData.last_enriched_at = new Date().toISOString();
    } else if (existingSummary === null) {
      // Path (b): Missing generative_summary — persist Places immediately, run Gemini in background
      wineryData.generative_summary = hasValidGenerativeSummary(wineryData.generative_summary)
        ? wineryData.generative_summary
        : null;
      wineryData.last_enriched_at = null;
      shouldDispatchBackgroundAi = true;
      stampLastEnrichedAtInBackground = true;
    } else {
      // Path (c): Stale (> 30d or null last_enriched_at) refresh with existing valid generative_summary
      if (existingRecord !== null) {
        preserveExistingAiFields(wineryData, existingRecord, existingSummary);
      }
      wineryData.last_enriched_at = new Date().toISOString();
      shouldDispatchBackgroundAi = true;
      stampLastEnrichedAtInBackground = false;
    }

    // 5. Upsert via Hybrid Pattern (RPC) before dispatching background work
    const { error: upsertError } = await supabaseClient.rpc('bulk_upsert_wineries', {
      p_wineries_data: [wineryData],
    });

    if (upsertError) throw upsertError;

    // 6. Fetch the updated record to return to client
    const { data: updatedWinery, error: fetchError } = await supabaseClient
      .from('wineries')
      .select('*')
      .eq('google_place_id', placeId)
      .single();

    if (fetchError) throw fetchError;
    if (!isRecord(updatedWinery)) {
      throw new Error('Failed to load persisted winery record');
    }

    // 7. Dispatch background Gemini enrichment only after synchronous persistence succeeds
    if (shouldDispatchBackgroundAi) {
      scheduleBackgroundTask(
        runBackgroundGeminiEnrichment({
          supabaseClient,
          placeId,
          existingWineryId,
          wineryName: wineryData.name,
          wineryAddress: wineryData.address,
          googleReviews: wineryData.reviews ?? [],
          stampLastEnrichedAt: stampLastEnrichedAtInBackground,
        }),
      );
    }

    const googlePlaceId = typeof updatedWinery.google_place_id === 'string'
      ? updatedWinery.google_place_id
      : placeId;
    const responsePayload: Record<string, unknown> = {
      ...updatedWinery,
      id: googlePlaceId,
      dbId: Number(updatedWinery.id),
    };
    if (shouldDispatchBackgroundAi) {
      responsePayload.ai_enrichment_pending = true;
    }

    return new Response(
      JSON.stringify(responsePayload),
      { headers: { ...corsHeaders, 'Content-Type': 'application/json' } },
    );
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    return new Response(
      JSON.stringify({ error: message }),
      { status: 400, headers: { ...corsHeaders, 'Content-Type': 'application/json' } },
    );
  }
};

Deno.serve(handler)
