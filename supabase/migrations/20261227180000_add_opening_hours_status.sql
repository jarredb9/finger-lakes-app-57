-- Migration: 20261227180000_add_opening_hours_status.sql
-- Description: Expand-and-contract migration adding tri-state opening_hours_status,
--              reconciling corrupted/empty opening_hours JSONB payloads, hardening
--              bulk_upsert_wineries against 'null'::jsonb clobbering and invalid
--              opening_hours payloads, and expanding get_winery_details_by_id.
-- ADR References: ADR-0007, ADR-0014, ADR-0015
-- Tracking: Issue #75 (Phase 1, Task 2 - TDD Green phase)

-- ============================================================================
-- 1. Column Expansion
-- ============================================================================

ALTER TABLE public.wineries
  ADD COLUMN IF NOT EXISTS opening_hours_status text;

COMMENT ON COLUMN public.wineries.opening_hours_status IS
  'Tri-state operational hours status: ''available'' (valid structured schedule), ''unlisted'' (authoritatively confirmed absent during enriched fetch), or NULL (un-enriched or legacy pending auto-heal).';

-- ============================================================================
-- 2. Preceding Idempotent Data Reconciliation (ADR-0014)
-- ============================================================================

-- 2.1 Normalize corrupted, empty, or non-structured opening_hours JSONB payloads to SQL NULL
--     without modifying opening_hours_status or last_enriched_at.
UPDATE public.wineries
SET opening_hours = NULL
WHERE opening_hours IS NOT NULL
  AND NOT (
    jsonb_typeof(opening_hours) = 'object'
    AND (
      (CASE
        WHEN jsonb_typeof(opening_hours->'periods') = 'array'
          THEN jsonb_array_length(opening_hours->'periods') > 0
        ELSE false
      END)
      OR (CASE
        WHEN jsonb_typeof(opening_hours->'weekday_text') = 'array'
          THEN jsonb_array_length(opening_hours->'weekday_text') > 0
        ELSE false
      END)
      OR (CASE
        WHEN jsonb_typeof(opening_hours->'weekdayDescriptions') = 'array'
          THEN jsonb_array_length(opening_hours->'weekdayDescriptions') > 0
        ELSE false
      END)
    )
  );

-- 2.2 Normalize any invalid opening_hours_status values to NULL prior to adding CHECK constraint.
UPDATE public.wineries
SET opening_hours_status = NULL
WHERE opening_hours_status IS NOT NULL
  AND opening_hours_status NOT IN ('available', 'unlisted');

-- ============================================================================
-- 3. Idempotent CHECK Constraint (ADR-0014)
-- ============================================================================

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'wineries_opening_hours_status_check'
      AND conrelid = 'public.wineries'::regclass
  ) THEN
    ALTER TABLE public.wineries
      ADD CONSTRAINT wineries_opening_hours_status_check
      CHECK (
        opening_hours_status IS NULL
        OR opening_hours_status IN ('available', 'unlisted')
      );
  END IF;
END $$;

-- ============================================================================
-- 4. Hardened public.bulk_upsert_wineries(jsonb[]) (ADR-0007 / ADR-0015)
-- ============================================================================

CREATE OR REPLACE FUNCTION public.bulk_upsert_wineries(p_wineries_data jsonb[])
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'auth', 'pg_temp'
AS $function$
DECLARE
  winery_record jsonb;
  v_enrichment_tier text;
  v_raw_opening_hours jsonb;
  v_opening_hours jsonb;
  v_raw_opening_hours_status text;
  v_opening_hours_status text;
  v_raw_reviews jsonb;
  v_reviews jsonb;
BEGIN
  FOREACH winery_record IN ARRAY p_wineries_data LOOP
    v_enrichment_tier := COALESCE(winery_record->>'enrichment_tier', 'basic');
    v_raw_opening_hours := NULLIF(winery_record->'opening_hours', 'null'::jsonb);

    -- Validate opening_hours as a JSON object containing at least one non-empty schedule array.
    IF v_raw_opening_hours IS NOT NULL
       AND jsonb_typeof(v_raw_opening_hours) = 'object'
       AND (
         (CASE
           WHEN jsonb_typeof(v_raw_opening_hours->'periods') = 'array'
             THEN jsonb_array_length(v_raw_opening_hours->'periods') > 0
           ELSE false
         END)
         OR (CASE
           WHEN jsonb_typeof(v_raw_opening_hours->'weekday_text') = 'array'
             THEN jsonb_array_length(v_raw_opening_hours->'weekday_text') > 0
           ELSE false
         END)
         OR (CASE
           WHEN jsonb_typeof(v_raw_opening_hours->'weekdayDescriptions') = 'array'
             THEN jsonb_array_length(v_raw_opening_hours->'weekdayDescriptions') > 0
           ELSE false
         END)
       ) THEN
      v_opening_hours := v_raw_opening_hours;
    ELSE
      v_opening_hours := NULL;
    END IF;

    -- Tri-state opening_hours_status transition logic (pass invalid values through for 23514).
    v_raw_opening_hours_status := winery_record->>'opening_hours_status';
    IF v_raw_opening_hours_status IS NOT NULL
       AND v_raw_opening_hours_status NOT IN ('available', 'unlisted') THEN
      v_opening_hours_status := v_raw_opening_hours_status;
    ELSIF v_opening_hours IS NOT NULL THEN
      v_opening_hours_status := 'available';
    ELSIF v_enrichment_tier = 'enriched' AND v_raw_opening_hours_status = 'unlisted' THEN
      v_opening_hours_status := 'unlisted';
    ELSE
      v_opening_hours_status := NULL;
    END IF;

    -- Strip 'null'::jsonb and guard basic-tier empty reviews arrays.
    v_raw_reviews := NULLIF(winery_record->'reviews', 'null'::jsonb);
    IF v_raw_reviews IS NULL THEN
      v_reviews := NULL;
    ELSIF v_enrichment_tier = 'enriched' THEN
      v_reviews := v_raw_reviews;
    ELSIF (CASE
      WHEN jsonb_typeof(v_raw_reviews) = 'array'
        THEN jsonb_array_length(v_raw_reviews) > 0
      ELSE false
    END) THEN
      v_reviews := v_raw_reviews;
    ELSE
      v_reviews := NULL;
    END IF;

    INSERT INTO public.wineries (
      google_place_id,
      name,
      address,
      latitude,
      longitude,
      phone,
      website,
      google_rating,
      user_rating_count,
      opening_hours,
      opening_hours_status,
      reviews,
      reservable,
      enrichment_tier,
      last_enriched_at,
      generative_summary,
      neighborhood_summary,
      editorial_summary,
      primary_photo_reference,
      photo_references,
      allows_dogs,
      good_for_children,
      outdoor_seating,
      has_ev_charging,
      serves_wine,
      parking_options,
      accessibility_flags,
      varietals,
      vibe_tags,
      last_action_timestamp,
      revision_id
    ) VALUES (
      winery_record->>'google_place_id',
      winery_record->>'name',
      winery_record->>'address',
      (winery_record->>'latitude')::double precision,
      (winery_record->>'longitude')::double precision,
      winery_record->>'phone',
      winery_record->>'website',
      (CASE WHEN (winery_record->>'google_rating')::double precision > 0 THEN (winery_record->>'google_rating')::double precision ELSE NULL END),
      (CASE WHEN (winery_record->>'user_rating_count')::integer > 0 THEN (winery_record->>'user_rating_count')::integer ELSE NULL END),
      v_opening_hours,
      v_opening_hours_status,
      v_reviews,
      (winery_record->>'reservable')::boolean,
      v_enrichment_tier,
      NULLIF(winery_record->>'last_enriched_at', '')::timestamptz,
      NULLIF(winery_record->'generative_summary', 'null'::jsonb),
      NULLIF(winery_record->'neighborhood_summary', 'null'::jsonb),
      NULLIF(winery_record->'editorial_summary', 'null'::jsonb),
      winery_record->>'primary_photo_reference',
      NULLIF(winery_record->'photo_references', 'null'::jsonb),
      (winery_record->>'allows_dogs')::boolean,
      (winery_record->>'good_for_children')::boolean,
      (winery_record->>'outdoor_seating')::boolean,
      (winery_record->>'has_ev_charging')::boolean,
      (winery_record->>'serves_wine')::boolean,
      NULLIF(winery_record->'parking_options', 'null'::jsonb),
      NULLIF(winery_record->'accessibility_flags', 'null'::jsonb),
      NULLIF(winery_record->'varietals', 'null'::jsonb),
      (CASE
        WHEN jsonb_typeof(winery_record->'vibe_tags') = 'array'
        THEN ARRAY(SELECT jsonb_array_elements_text(winery_record->'vibe_tags'))
        ELSE '{}'::text[]
      END),
      now(),
      gen_random_uuid()
    ) ON CONFLICT (google_place_id) DO UPDATE SET
      name = COALESCE(EXCLUDED.name, wineries.name),
      address = COALESCE(EXCLUDED.address, wineries.address),
      latitude = COALESCE(EXCLUDED.latitude, wineries.latitude),
      longitude = COALESCE(EXCLUDED.longitude, wineries.longitude),
      phone = COALESCE(EXCLUDED.phone, wineries.phone),
      website = COALESCE(EXCLUDED.website, wineries.website),
      google_rating = CASE
        WHEN EXCLUDED.google_rating IS NOT NULL AND EXCLUDED.google_rating > 0 THEN EXCLUDED.google_rating
        WHEN wineries.google_rating IS NOT NULL AND wineries.google_rating > 0 THEN wineries.google_rating
        ELSE NULL
      END,
      user_rating_count = CASE
        WHEN EXCLUDED.user_rating_count IS NOT NULL AND EXCLUDED.user_rating_count > 0 THEN EXCLUDED.user_rating_count
        WHEN wineries.user_rating_count IS NOT NULL AND wineries.user_rating_count > 0 THEN wineries.user_rating_count
        ELSE NULL
      END,
      opening_hours = CASE
        WHEN EXCLUDED.opening_hours IS NOT NULL THEN EXCLUDED.opening_hours
        WHEN EXCLUDED.enrichment_tier = 'enriched' AND EXCLUDED.opening_hours_status = 'unlisted' THEN NULL
        ELSE wineries.opening_hours
      END,
      opening_hours_status = CASE
        WHEN EXCLUDED.opening_hours_status IS NOT NULL AND EXCLUDED.opening_hours_status NOT IN ('available', 'unlisted') THEN EXCLUDED.opening_hours_status
        WHEN EXCLUDED.opening_hours IS NOT NULL THEN 'available'
        WHEN EXCLUDED.enrichment_tier = 'enriched' AND EXCLUDED.opening_hours_status = 'unlisted' THEN 'unlisted'
        ELSE wineries.opening_hours_status
      END,
      reviews = CASE
        WHEN EXCLUDED.reviews IS NOT NULL AND (
          EXCLUDED.enrichment_tier = 'enriched'
          OR (CASE
            WHEN jsonb_typeof(EXCLUDED.reviews) = 'array'
              THEN jsonb_array_length(EXCLUDED.reviews) > 0
            ELSE false
          END)
        ) THEN EXCLUDED.reviews
        ELSE wineries.reviews
      END,
      reservable = COALESCE(EXCLUDED.reservable, wineries.reservable),
      enrichment_tier = CASE
        WHEN wineries.enrichment_tier = 'enriched' THEN 'enriched'
        ELSE COALESCE(EXCLUDED.enrichment_tier, wineries.enrichment_tier)
      END,
      last_enriched_at = CASE
        WHEN EXCLUDED.enrichment_tier = 'enriched' THEN EXCLUDED.last_enriched_at
        ELSE wineries.last_enriched_at
      END,
      generative_summary = COALESCE(EXCLUDED.generative_summary, wineries.generative_summary),
      neighborhood_summary = COALESCE(EXCLUDED.neighborhood_summary, wineries.neighborhood_summary),
      editorial_summary = COALESCE(EXCLUDED.editorial_summary, wineries.editorial_summary),
      primary_photo_reference = COALESCE(EXCLUDED.primary_photo_reference, wineries.primary_photo_reference),
      photo_references = COALESCE(EXCLUDED.photo_references, wineries.photo_references),
      allows_dogs = COALESCE(EXCLUDED.allows_dogs, wineries.allows_dogs),
      good_for_children = COALESCE(EXCLUDED.good_for_children, wineries.good_for_children),
      outdoor_seating = COALESCE(EXCLUDED.outdoor_seating, wineries.outdoor_seating),
      has_ev_charging = COALESCE(EXCLUDED.has_ev_charging, wineries.has_ev_charging),
      serves_wine = COALESCE(EXCLUDED.serves_wine, wineries.serves_wine),
      parking_options = COALESCE(EXCLUDED.parking_options, wineries.parking_options),
      accessibility_flags = COALESCE(EXCLUDED.accessibility_flags, wineries.accessibility_flags),
      varietals = CASE
        WHEN EXCLUDED.varietals IS NOT NULL AND (CASE
          WHEN jsonb_typeof(EXCLUDED.varietals) = 'array'
            THEN jsonb_array_length(EXCLUDED.varietals) > 0
          ELSE false
        END)
        THEN EXCLUDED.varietals
        ELSE wineries.varietals
      END,
      vibe_tags = CASE
        WHEN EXCLUDED.vibe_tags IS NOT NULL AND cardinality(EXCLUDED.vibe_tags) > 0
        THEN EXCLUDED.vibe_tags
        ELSE wineries.vibe_tags
      END,
      last_action_timestamp = EXCLUDED.last_action_timestamp,
      revision_id = EXCLUDED.revision_id;
  END LOOP;
END;
$function$;

ALTER FUNCTION public.bulk_upsert_wineries(jsonb[]) OWNER TO postgres;
REVOKE ALL ON FUNCTION public.bulk_upsert_wineries(jsonb[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.bulk_upsert_wineries(jsonb[]) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION public.bulk_upsert_wineries(jsonb[]) TO service_role;

-- ============================================================================
-- 5. Expanded public.get_winery_details_by_id(integer) (ADR-0007 / ADR-0015)
-- ============================================================================

DROP FUNCTION IF EXISTS public.get_winery_details_by_id(integer);
CREATE OR REPLACE FUNCTION public.get_winery_details_by_id(
  p_winery_id integer
) RETURNS TABLE(
  id integer,
  google_place_id text,
  name text,
  address text,
  latitude numeric,
  longitude numeric,
  phone text,
  website text,
  google_rating numeric,
  user_rating_count integer,
  opening_hours jsonb,
  opening_hours_status text,
  reviews jsonb,
  reservable boolean,
  is_favorite boolean,
  on_wishlist boolean,
  user_visited boolean,
  is_favorite_private boolean,
  on_wishlist_private boolean,
  visits jsonb,
  trip_info jsonb,
  enrichment_tier text,
  last_enriched_at timestamp with time zone,
  generative_summary jsonb,
  neighborhood_summary jsonb,
  editorial_summary jsonb,
  primary_photo_reference text,
  photo_references jsonb,
  allows_dogs boolean,
  good_for_children boolean,
  outdoor_seating boolean,
  has_ev_charging boolean,
  serves_wine boolean,
  parking_options jsonb,
  accessibility_flags jsonb,
  varietals jsonb,
  vibe_tags text[]
)
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path TO 'public', 'pg_temp'
AS $function$
DECLARE
  user_uuid uuid := auth.uid();
BEGIN
  RETURN QUERY SELECT
    w.id,
    w.google_place_id,
    w.name::text,
    w.address,
    w.latitude,
    w.longitude,
    w.phone::text,
    w.website::text,
    w.google_rating,
    w.user_rating_count,
    w.opening_hours,
    w.opening_hours_status,
    w.reviews,
    w.reservable,
    EXISTS(SELECT 1 FROM public.favorites f WHERE f.winery_id = w.id AND f.user_id = user_uuid) as is_favorite,
    EXISTS(SELECT 1 FROM public.wishlist wl WHERE wl.winery_id = w.id AND wl.user_id = user_uuid) as on_wishlist,
    EXISTS(SELECT 1 FROM public.visits v WHERE v.winery_id = w.id AND v.user_id = user_uuid) as user_visited,
    COALESCE((SELECT f.is_private FROM public.favorites f WHERE f.winery_id = w.id AND f.user_id = user_uuid), false) as is_favorite_private,
    COALESCE((SELECT wi.is_private FROM public.wishlist wi WHERE wi.winery_id = w.id AND wi.user_id = user_uuid), false) as on_wishlist_private,
    (
      SELECT COALESCE(jsonb_agg(
        jsonb_build_object(
          'id', v.id,
          'visit_date', v.visit_date,
          'rating', v.rating,
          'user_review', v.user_review,
          'photos', v.photos,
          'is_private', v.is_private
        ) ORDER BY v.visit_date DESC
      ), '[]'::jsonb) FROM public.visits v WHERE v.winery_id = w.id AND v.user_id = user_uuid
    ) as visits,
    (
      SELECT COALESCE(jsonb_agg(
        jsonb_build_object(
          'trip_id', t.id,
          'trip_name', t.name,
          'trip_date', t.trip_date,
          'notes', tw.notes,
          'visit_order', tw.visit_order
        ) ORDER BY t.trip_date ASC, tw.visit_order ASC
      ), '[]'::jsonb)
      FROM public.trip_wineries tw
      JOIN public.trips t ON tw.trip_id = t.id
      WHERE tw.winery_id = w.id
      AND (
        t.user_id = user_uuid
        OR EXISTS (
          SELECT 1 FROM public.trip_members tm WHERE tm.trip_id = t.id AND tm.user_id = user_uuid
        )
      )
      AND t.trip_date >= CURRENT_DATE
    ) as trip_info,
    w.enrichment_tier,
    w.last_enriched_at,
    w.generative_summary,
    w.neighborhood_summary,
    w.editorial_summary,
    w.primary_photo_reference,
    w.photo_references,
    w.allows_dogs,
    w.good_for_children,
    w.outdoor_seating,
    w.has_ev_charging,
    w.serves_wine,
    w.parking_options,
    w.accessibility_flags,
    w.varietals,
    w.vibe_tags
  FROM public.wineries w
  WHERE w.id = p_winery_id;
END;
$function$;

ALTER FUNCTION public.get_winery_details_by_id(integer) OWNER TO postgres;
REVOKE ALL ON FUNCTION public.get_winery_details_by_id(integer) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_winery_details_by_id(integer) TO authenticated, service_role;
