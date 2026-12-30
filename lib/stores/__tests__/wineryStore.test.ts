import { createMockWinery, createMockVisit } from '@/lib/test-utils/fixtures';
import { Winery, WineryDbId, GooglePlaceId, toGooglePlaceId, toWineryDbId } from '@/lib/types';
import { createClient } from '@/utils/supabase/client';
import { useWineryStore } from '../wineryStore';

const mockRpc = jest.fn().mockResolvedValue({ data: [], error: null });
const mockInvoke = jest.fn().mockResolvedValue({ data: null, error: null });
const mockFrom = jest.fn(() => ({
  select: jest.fn(() => ({
    eq: jest.fn(() => ({
      maybeSingle: jest.fn().mockResolvedValue({ data: null, error: null }),
      single: jest.fn().mockResolvedValue({ data: null, error: null }),
    })),
  })),
}));

(globalThis as any)._WINERY_MOCKS = {
  mockRpc,
  mockInvoke,
  mockFrom,
};

jest.mock('@/utils/supabase/client', () => ({
  createClient: jest.fn(() => ({
    rpc: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockRpc(...args),
    functions: {
      invoke: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockInvoke(...args),
    },
    from: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockFrom(...args),
  })),
}));

jest.mock('@/lib/utils', () => {
  const actual = jest.requireActual('@/lib/utils');
  return {
    ...actual,
    invokeFunction: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockInvoke(...args),
  };
});

describe('WineryUIStore: ensureWineryDetails', () => {
  beforeEach(() => {
    window._E2E_SKIP_WINERY_INJECTION = true;
    window._E2E_SKIP_DETAILS_MOCK = true;
    mockRpc.mockResolvedValue({ data: [], error: null });
    mockInvoke.mockResolvedValue({ data: null, error: null });
    useWineryStore.getState().reset();
  });

  it('returns cached details if they exist and data is consistent', async () => {
    const winery: Winery = {
      ...createMockWinery(),
      openingHours: { weekday_text: ['Mon: Open'] },
      userVisited: true,
      visits: [createMockVisit()],
      enrichment_tier: 'enriched',
      reviews: [{ author_name: 'Tester', rating: 5, text: 'Great!', time: 12345, relative_time_description: 'today' }],
      userRatingCount: 10,
      generative_summary: 'Great winery summary',
      vibe_tags: ['Dog Friendly']
    };
    
    useWineryStore.setState({ persistentWineries: [winery] });

    const result = await useWineryStore.getState().ensureWineryDetails(winery.id);

    expect(result).toEqual(winery);
    expect(mockRpc).not.toHaveBeenCalled();
    expect(mockInvoke).not.toHaveBeenCalled();
  });

  it('triggers background revalidation (Stale-While-Revalidate) when cached winery is older than 30 days', async () => {
    const fortyDaysAgo = new Date(Date.now() - 40 * 24 * 60 * 60 * 1000).toISOString();
    const staleWinery: Winery = {
      ...createMockWinery(),
      openingHours: { weekday_text: ['Mon: Open'] },
      userVisited: false,
      enrichment_tier: 'enriched',
      last_enriched_at: fortyDaysAgo,
      reviews: [{ author_name: 'Tester', rating: 5, text: 'Great!', time: 12345, relative_time_description: 'today' }],
      userRatingCount: 10,
      generative_summary: 'Great winery summary',
      vibe_tags: ['Dog Friendly']
    };
    
    useWineryStore.setState({ persistentWineries: [staleWinery] });

    // ensureWineryDetails should return the stale data immediately for snappy UI
    const result = await useWineryStore.getState().ensureWineryDetails(staleWinery.id);
    expect(result).toEqual(staleWinery);

    // And fire background revalidation to get-winery-details
    expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: staleWinery.id } });
    expect(mockInvoke).toHaveBeenCalledTimes(1);

    // Calling it again while in-flight should NOT trigger duplicate background calls
    await useWineryStore.getState().ensureWineryDetails(staleWinery.id);
    expect(mockInvoke).toHaveBeenCalledTimes(1);
  });

  it('bypasses early cache return and fetches fresh details if cached winery has rating of 0', async () => {
    const zeroRatingWinery: Winery = {
      ...createMockWinery(),
      rating: 0,
      dbId: 456 as WineryDbId,
      openingHours: { weekday_text: ['Mon: Open'] },
      userVisited: false,
      enrichment_tier: 'enriched',
      reviews: [{ author_name: 'Tester', rating: 5, text: 'Great!', time: 12345, relative_time_description: 'today' }],
      userRatingCount: 10,
      generative_summary: 'Great winery summary',
      vibe_tags: ['Dog Friendly']
    };
    
    useWineryStore.setState({ persistentWineries: [zeroRatingWinery] });

    mockRpc.mockResolvedValueOnce({
      data: [{
        ...zeroRatingWinery,
        google_rating: 4.8
      }],
      error: null
    });

    await useWineryStore.getState().ensureWineryDetails(zeroRatingWinery.id);

    // Should fetch from DB because rating: 0 is treated as corrupted/invalid
    expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 456 });
  });

  it('resolves targetDbId directly from numeric placeId string when winery is not in local cache', async () => {
    useWineryStore.setState({ persistentWineries: [] });

    mockRpc.mockResolvedValueOnce({
      data: [{
        ...createMockWinery(),
        id: 789,
        google_place_id: 'place_mock_789'
      }],
      error: null
    });

    await useWineryStore.getState().ensureWineryDetails('789' as GooglePlaceId);

    expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 789 });
  });

  it('FORCES fetch if userVisited is true but visits are missing (Ghost State)', async () => {
    const ghostWinery: Winery = {
      ...createMockWinery(),
      dbId: 123 as WineryDbId,
      openingHours: { weekday_text: ['Mon: Open'] }, 
      userVisited: true, 
      visits: [] 
    };
    
    useWineryStore.setState({ persistentWineries: [ghostWinery] });

    // Mock RPC Success
    mockRpc.mockResolvedValueOnce({ 
      data: [{ 
        ...ghostWinery, 
        visits: [createMockVisit({ id: 'recovered-visit' })] 
      }], 
      error: null 
    });

    await useWineryStore.getState().ensureWineryDetails(ghostWinery.id);

    expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 123 });
  });

  it('FORCES fetch if userVisited is true but visits is undefined', async () => {
    const ghostWinery: Winery = {
      ...createMockWinery(),
      dbId: 123 as WineryDbId,
      openingHours: { weekday_text: ['Mon: Open'] },
      userVisited: true,
      visits: undefined
    };
    
    useWineryStore.setState({ persistentWineries: [ghostWinery] });

    await useWineryStore.getState().ensureWineryDetails(ghostWinery.id);

    expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 123 });
  });
});

describe('WineryUIStore: fetchWineryData', () => {
  beforeEach(() => {
    mockRpc.mockResolvedValue({ data: [], error: null });
    useWineryStore.getState().reset();
  });

  it('fetches map markers and hydrates them into useWineryStore', async () => {
    const mockMarker = {
      id: 999,
      google_place_id: 'test-google-id',
      name: 'Test Winery',
      latitude: 42.123,
      longitude: -76.456,
      is_favorite: true,
      on_wishlist: false,
      user_visited: true,
      is_favorite_private: false,
      on_wishlist_private: false
    };

    mockRpc.mockResolvedValueOnce({
      data: [mockMarker],
      error: null
    });

    await useWineryStore.getState().fetchWineryData('test-user-id');

    expect(mockRpc).toHaveBeenCalledWith('get_map_markers', { p_user_id: 'test-user-id' });
    
    const persistentWineries = useWineryStore.getState().persistentWineries;
    expect(persistentWineries).toHaveLength(1);
    expect(persistentWineries[0].id).toBe('test-google-id');
    expect(persistentWineries[0].dbId).toBe(999);
    expect(persistentWineries[0].isFavorite).toBe(true);
    expect(persistentWineries[0].userVisited).toBe(true);
  });

  it('handles database errors gracefully', async () => {
    const consoleSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    mockRpc.mockResolvedValueOnce({
      data: null,
      error: new Error('DB Error')
    });

    await useWineryStore.getState().fetchWineryData('test-user-id');

    expect(consoleSpy).toHaveBeenCalledWith('Failed to fetch map markers:', expect.any(Error));
    consoleSpy.mockRestore();
  });

  describe('Canonical useWineryStore State Consolidation (ST-02 & ST-03)', () => {
    it('manages persistentWineries directly in useWineryStore state', () => {
      const winery = createMockWinery({ id: 'winery-reactivity-1' as any, name: 'Reactivity Winery' });

      expect(useWineryStore.getState().persistentWineries).toBeDefined();

      useWineryStore.getState().upsertWinery(winery);

      const updated = useWineryStore.getState().persistentWineries.find((w: any) => w.id === 'winery-reactivity-1');
      expect(updated).toBeDefined();
      expect(updated?.name).toBe('Reactivity Winery');
    });

    it('strips duplicate visits array from winery cache (ST-03 single source of truth in visitStore)', () => {
      const mockVisit = createMockVisit({ id: 101 as any, winery_id: 50 as WineryDbId });
      const wineryWithDuplicateVisits = createMockWinery({
        id: 'winery-with-visits' as any,
        name: 'Winery With Embedded Visits',
        visits: [mockVisit],
        userVisited: true,
      });

      useWineryStore.getState().upsertWinery(wineryWithDuplicateVisits);

      const stored = useWineryStore.getState().persistentWineries.find((w: any) => w.id === 'winery-with-visits');
      expect(stored).toBeDefined();
      expect(stored?.visits).toEqual([]);
      expect(stored?.userVisited).toBe(true);
    });

    it('supports direct bulkUpsertWineries and getWinery on useWineryStore', () => {
      const w1 = createMockWinery({ id: 'bulk-1' as any, dbId: 101 as any, name: 'Bulk 1' });
      const w2 = createMockWinery({ id: 'bulk-2' as any, dbId: 102 as any, name: 'Bulk 2' });

      useWineryStore.getState().bulkUpsertWineries([w1, w2]);

      expect(useWineryStore.getState().getWinery('bulk-1')).toBeDefined();
      expect(useWineryStore.getState().getWinery('bulk-2')?.name).toBe('Bulk 2');
    });
  });

  describe('WineryUIStore: addVisitToWinery (ADR-0001 Wishlist Auto-Clear & Matching)', () => {
    beforeEach(() => {
      useWineryStore.getState().reset();
    });

    it('clears onWishlist and wishlistIsPrivate and sets userVisited: true when matching by Place ID', () => {
      const winery = createMockWinery({
        id: 'winery-wishlist-place-1' as GooglePlaceId,
        dbId: 101 as WineryDbId,
        userVisited: false,
        onWishlist: true,
        wishlistIsPrivate: true,
      });

      useWineryStore.setState({ persistentWineries: [winery] });

      const mockVisit = createMockVisit({ id: 'visit-1' as any, winery_id: 101 as WineryDbId });
      useWineryStore.getState().addVisitToWinery(winery.id, mockVisit);

      const updated = useWineryStore.getState().persistentWineries.find(w => w.id === winery.id);
      expect(updated).toBeDefined();
      expect(updated?.userVisited).toBe(true);
      expect(updated?.onWishlist).toBe(false);
      expect(updated?.wishlistIsPrivate).toBe(false);
    });

    it('matches by numeric dbId and clears onWishlist and wishlistIsPrivate and sets userVisited: true', () => {
      const winery = createMockWinery({
        id: 'winery-wishlist-db-num' as GooglePlaceId,
        dbId: 202 as WineryDbId,
        userVisited: false,
        onWishlist: true,
        wishlistIsPrivate: true,
      });

      useWineryStore.setState({ persistentWineries: [winery] });

      const mockVisit = createMockVisit({ id: 'visit-2' as any, winery_id: 202 as WineryDbId });
      useWineryStore.getState().addVisitToWinery('202' as GooglePlaceId, mockVisit);

      const updated = useWineryStore.getState().persistentWineries.find(w => w.dbId === 202);
      expect(updated).toBeDefined();
      expect(updated?.userVisited).toBe(true);
      expect(updated?.onWishlist).toBe(false);
      expect(updated?.wishlistIsPrivate).toBe(false);
    });

    it('matches by string dbId and clears onWishlist and wishlistIsPrivate and sets userVisited: true', () => {
      const winery = createMockWinery({
        id: 'winery-wishlist-db-str' as GooglePlaceId,
        dbId: 303 as WineryDbId,
        userVisited: false,
        onWishlist: true,
        wishlistIsPrivate: false,
      });

      useWineryStore.setState({ persistentWineries: [winery] });

      const mockVisit = createMockVisit({ id: 'visit-3' as any, winery_id: 303 as WineryDbId });
      useWineryStore.getState().addVisitToWinery(303 as any, mockVisit);

      const updated = useWineryStore.getState().persistentWineries.find(w => w.dbId === 303);
      expect(updated).toBeDefined();
      expect(updated?.userVisited).toBe(true);
      expect(updated?.onWishlist).toBe(false);
      expect(updated?.wishlistIsPrivate).toBe(false);
    });

    it('preserves other winery properties while clearing wishlist flags and updating userVisited', () => {
      const winery = createMockWinery({
        id: 'winery-wishlist-preserve' as GooglePlaceId,
        dbId: 404 as WineryDbId,
        name: 'Preserved Estate',
        isFavorite: true,
        favoriteIsPrivate: true,
        rating: 4.9,
        userVisited: false,
        onWishlist: true,
        wishlistIsPrivate: true,
      });

      useWineryStore.setState({ persistentWineries: [winery] });

      const mockVisit = createMockVisit({ id: 'visit-4' as any, winery_id: 404 as WineryDbId });
      useWineryStore.getState().addVisitToWinery(winery.id, mockVisit);

      const updated = useWineryStore.getState().persistentWineries.find(w => w.id === winery.id);
      expect(updated).toBeDefined();
      expect(updated?.name).toBe('Preserved Estate');
      expect(updated?.isFavorite).toBe(true);
      expect(updated?.favoriteIsPrivate).toBe(true);
      expect(updated?.rating).toBe(4.9);
      expect(updated?.userVisited).toBe(true);
      expect(updated?.onWishlist).toBe(false);
      expect(updated?.wishlistIsPrivate).toBe(false);
    });
  });

  describe('WineryUIStore: Phase 2 Numeric ID On-Demand Enrichment & Revalidation Hardening', () => {
    beforeEach(() => {
      window._E2E_SKIP_WINERY_INJECTION = true;
      window._E2E_SKIP_DETAILS_MOCK = true;
      mockRpc.mockReset().mockResolvedValue({ data: [], error: null });
      mockInvoke.mockReset().mockResolvedValue({ data: null, error: null });
      useWineryStore.getState().reset();
    });

    it('resolves google_place_id and invokes Edge Function get-winery-details when ensureWineryDetails(\'2988\') receives DB data without opening_hours', async () => {
      mockRpc.mockResolvedValueOnce({
        data: [{
          id: 2988,
          google_place_id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: null,
          enrichment_tier: 'basic',
        }],
        error: null,
      });

      mockInvoke.mockResolvedValueOnce({
        data: {
          id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: { weekday_text: ['Mon: 10am-5pm'] },
          enrichment_tier: 'enriched',
        },
        error: null,
      });

      const result = await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);

      expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 2988 });
      expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: 'ChIJ_mock_2988' } });
      expect(result).toBeDefined();
      expect(result?.id).toBe('ChIJ_mock_2988');
      expect(result?.dbId).toBe(2988);
      expect(result?.openingHours?.weekday_text).toEqual(['Mon: 10am-5pm']);
      expect(useWineryStore.getState().loadingWineryId).toBeNull();
      expect(useWineryStore.getState().getWinery('2988')?.openingHours?.weekday_text).toEqual(['Mon: 10am-5pm']);
    });

    it('returns standardized dbData with openingHours: null, logs warning, and clears loadingWineryId when google_place_id is missing from dbData', async () => {
      const consoleWarnSpy = jest.spyOn(console, 'warn').mockImplementation(() => {});

      mockRpc.mockResolvedValueOnce({
        data: [{
          id: 2988,
          google_place_id: null,
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: null,
          enrichment_tier: 'basic',
        }],
        error: null,
      });

      const result = await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);

      expect(mockInvoke).not.toHaveBeenCalled();
      expect(result).not.toBeNull();
      expect(result?.dbId).toBe(2988);
      expect(result?.openingHours).toBeNull();
      expect(useWineryStore.getState().loadingWineryId).toBeNull();
      expect(consoleWarnSpy).toHaveBeenCalledWith(
        expect.stringContaining('[ensureWineryDetails] Winery 2988 has no google_place_id')
      );

      consoleWarnSpy.mockRestore();
    });

    it('returns standardized dbData with openingHours: null, clears loadingWineryId, and does not throw when Edge Function returns an error', async () => {
      const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

      mockRpc.mockResolvedValueOnce({
        data: [{
          id: 2988,
          google_place_id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: null,
          enrichment_tier: 'basic',
        }],
        error: null,
      });

      mockInvoke.mockResolvedValueOnce({
        data: null,
        error: new Error('Places API 500 Internal Error'),
      });

      const result = await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);

      expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: 'ChIJ_mock_2988' } });
      expect(result).not.toBeNull();
      expect(result?.dbId).toBe(2988);
      expect(result?.openingHours).toBeNull();
      expect(useWineryStore.getState().loadingWineryId).toBeNull();

      consoleErrorSpy.mockRestore();
    });

    it('handles Edge Function promise rejection gracefully without stalling loadingWineryId', async () => {
      const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

      mockRpc.mockResolvedValueOnce({
        data: [{
          id: 2988,
          google_place_id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: null,
          enrichment_tier: 'basic',
        }],
        error: null,
      });

      mockInvoke.mockRejectedValueOnce(new Error('Network timeout'));

      const result = await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);

      expect(result).not.toBeNull();
      expect(result?.dbId).toBe(2988);
      expect(result?.openingHours).toBeNull();
      expect(useWineryStore.getState().loadingWineryId).toBeNull();

      consoleErrorSpy.mockRestore();
    });

    it('maintains loadingWineryId as \'2988\' while on-demand enrichment is pending and clears it upon completion', async () => {
      mockRpc.mockResolvedValueOnce({
        data: [{
          id: 2988,
          google_place_id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: null,
          enrichment_tier: 'basic',
        }],
        error: null,
      });

      let resolveDeferred!: (value: any) => void;
      const deferredPromise = new Promise((resolve) => {
        resolveDeferred = resolve;
      });

      mockInvoke.mockReturnValueOnce(deferredPromise);

      const promise = useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);

      // Give microtasks a turn to run RPC and set loadingWineryId
      await Promise.resolve();
      await Promise.resolve();

      expect(useWineryStore.getState().loadingWineryId).toBe('2988');

      resolveDeferred({
        data: {
          id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: { weekday_text: ['Mon: 10am-5pm'] },
          enrichment_tier: 'enriched',
        },
        error: null,
      });

      await promise;

      expect(useWineryStore.getState().loadingWineryId).toBeNull();
    });

    it('resolves google_place_id and triggers background revalidation when ensureWineryDetails is called with a numeric ID for a stale cached winery', async () => {
      const fortyDaysAgo = new Date(Date.now() - 40 * 24 * 60 * 60 * 1000).toISOString();
      const staleWinery: Winery = {
        ...createMockWinery(),
        id: 'ChIJ_mock_2988' as GooglePlaceId,
        dbId: 2988 as WineryDbId,
        name: 'Seneca Shore Winery',
        openingHours: { weekday_text: ['Mon: 10am-5pm'] },
        userVisited: false,
        enrichment_tier: 'enriched',
        last_enriched_at: fortyDaysAgo,
        reviews: [{ author_name: 'Tester', rating: 5, text: 'Great!', time: 12345, relative_time_description: 'today' }],
        userRatingCount: 10,
        generative_summary: 'Great winery summary',
        vibe_tags: ['Dog Friendly'],
      };

      useWineryStore.setState({ persistentWineries: [staleWinery] });

      // When called with numeric ID '2988', ensureWineryDetails should return cached data immediately
      const result = await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);
      expect(result).toEqual(staleWinery);

      // And triggers background revalidation with canonical Place ID 'ChIJ_mock_2988'
      expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: 'ChIJ_mock_2988' } });
      expect(mockInvoke).toHaveBeenCalledTimes(1);

      // Consecutive calls while in-flight deduplicate calls
      await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);
      expect(mockInvoke).toHaveBeenCalledTimes(1);
    });

    it('cleans up inFlightRevalidations when background revalidation fails so subsequent requests are not stalled', async () => {
      const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});

      const fortyDaysAgo = new Date(Date.now() - 40 * 24 * 60 * 60 * 1000).toISOString();
      const staleWinery: Winery = {
        ...createMockWinery(),
        id: 'ChIJ_mock_2988' as GooglePlaceId,
        dbId: 2988 as WineryDbId,
        name: 'Seneca Shore Winery',
        openingHours: { weekday_text: ['Mon: 10am-5pm'] },
        userVisited: false,
        enrichment_tier: 'enriched',
        last_enriched_at: fortyDaysAgo,
        reviews: [{ author_name: 'Tester', rating: 5, text: 'Great!', time: 12345, relative_time_description: 'today' }],
        userRatingCount: 10,
        generative_summary: 'Great winery summary',
        vibe_tags: ['Dog Friendly'],
      };

      useWineryStore.setState({ persistentWineries: [staleWinery] });

      mockInvoke.mockRejectedValueOnce(new Error('Background fetch failed'));

      // First call triggers background revalidation which rejects
      await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);
      expect(mockInvoke).toHaveBeenCalledTimes(1);

      // Allow microtasks for .catch and .finally to execute
      await Promise.resolve();
      await Promise.resolve();

      // Subsequent call should be able to trigger revalidation again because inFlightRevalidations was cleaned up
      mockInvoke.mockResolvedValueOnce({
        data: {
          id: 'ChIJ_mock_2988',
          name: 'Seneca Shore Winery',
          latitude: 42.8,
          longitude: -76.9,
          opening_hours: { weekday_text: ['Mon: 10am-6pm'] },
          enrichment_tier: 'enriched',
        },
        error: null,
      });

      await useWineryStore.getState().ensureWineryDetails('2988' as GooglePlaceId);
      expect(mockInvoke).toHaveBeenCalledTimes(2);

      consoleErrorSpy.mockRestore();
    });
  });
});

describe('WineryUIStore: Operational Hours Auto-Healing, Unlisted No-Loop & Foreground Deduplication (Issue #75 / ADR-0015)', () => {
  interface Deferred<T> {
    promise: Promise<T>;
    resolve: (value: T) => void;
    reject: (reason?: unknown) => void;
  }

  function createDeferred<T>(): Deferred<T> {
    let resolveFn: ((value: T) => void) | null = null;
    let rejectFn: ((reason?: unknown) => void) | null = null;
    const promise = new Promise<T>((resolve, reject) => {
      resolveFn = resolve;
      rejectFn = reject;
    });
    return {
      promise,
      resolve: (value: T) => {
        if (!resolveFn) {
          throw new Error('Deferred resolve function was not initialized');
        }
        resolveFn(value);
      },
      reject: (reason?: unknown) => {
        if (!rejectFn) {
          throw new Error('Deferred reject function was not initialized');
        }
        rejectFn(reason);
      },
    };
  }

  function requirePlaceId(raw: string): GooglePlaceId {
    const id = toGooglePlaceId(raw);
    if (!id) {
      throw new Error(`Invalid test GooglePlaceId: ${raw}`);
    }
    return id;
  }

  function requireDbId(raw: number): WineryDbId {
    const id = toWineryDbId(raw);
    if (!id) {
      throw new Error(`Invalid test WineryDbId: ${raw}`);
    }
    return id;
  }

  beforeEach(() => {
    window._E2E_SKIP_WINERY_INJECTION = true;
    window._E2E_SKIP_DETAILS_MOCK = true;
    mockRpc.mockReset();
    mockInvoke.mockReset();
    mockFrom.mockClear();
    mockRpc.mockResolvedValue({ data: [], error: null });
    mockInvoke.mockResolvedValue({ data: null, error: null });
    useWineryStore.getState().reset();
  });

  it('auto-heals deadlocked fresh enriched cached and DB rows lacking valid openingHours when status is not unlisted', async () => {
    const freshTimestamp = new Date().toISOString();
    const deadlockedNullId = requirePlaceId('ChIJ_deadlocked_null');
    const cachedDeadlocked: Winery = {
      ...createMockWinery(),
      id: deadlockedNullId,
      dbId: requireDbId(401),
      enrichment_tier: 'enriched',
      last_enriched_at: freshTimestamp,
      openingHours: null,
      opening_hours_status: null,
      reviews: [{ author_name: 'Tester', rating: 5, text: 'Great wine', time: 1, relative_time_description: 'now' }],
      userRatingCount: 42,
      generative_summary: 'Existing summary',
      vibe_tags: ['Dog Friendly'],
    };

    useWineryStore.setState({ persistentWineries: [cachedDeadlocked] });

    mockRpc.mockResolvedValueOnce({
      data: [
        {
          id: 401,
          google_place_id: 'ChIJ_deadlocked_null',
          name: cachedDeadlocked.name,
          latitude: cachedDeadlocked.latitude,
          longitude: cachedDeadlocked.longitude,
          enrichment_tier: 'enriched',
          last_enriched_at: freshTimestamp,
          opening_hours: null,
          opening_hours_status: null,
          reviews: [{ author_name: 'Tester', rating: 5, text: 'Great wine', time: 1, relative_time_description: 'now' }],
          user_rating_count: 42,
          generative_summary: 'Existing summary',
          vibe_tags: ['Dog Friendly'],
          visits: [],
        },
      ],
      error: null,
    });
    mockInvoke.mockResolvedValueOnce({
      data: {
        id: 401,
        google_place_id: 'ChIJ_deadlocked_null',
        name: cachedDeadlocked.name,
        latitude: cachedDeadlocked.latitude,
        longitude: cachedDeadlocked.longitude,
        enrichment_tier: 'enriched',
        last_enriched_at: freshTimestamp,
        opening_hours: { weekday_text: ['Mon: 10am-5pm'] },
        opening_hours_status: 'available',
        reviews: [{ author_name: 'Tester', rating: 5, text: 'Great wine', time: 1, relative_time_description: 'now' }],
        user_rating_count: 42,
        generative_summary: 'Existing summary',
        vibe_tags: ['Dog Friendly'],
      },
      error: null,
    });

    const healedNull = await useWineryStore.getState().ensureWineryDetails(deadlockedNullId);
    expect(mockInvoke).toHaveBeenCalledTimes(1);
    expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: 'ChIJ_deadlocked_null' } });
    expect(healedNull?.openingHours?.weekday_text).toEqual(['Mon: 10am-5pm']);
    expect(healedNull?.opening_hours_status).toBe('available');
    expect(useWineryStore.getState().getWinery('ChIJ_deadlocked_null')?.opening_hours_status).toBe('available');

    mockRpc.mockClear();
    mockInvoke.mockClear();

    const deadlockedEmptyId = requirePlaceId('ChIJ_deadlocked_empty');
    const cachedBasic: Winery = {
      ...createMockWinery(),
      id: deadlockedEmptyId,
      dbId: requireDbId(402),
      enrichment_tier: 'basic',
      openingHours: null,
      opening_hours_status: null,
    };
    useWineryStore.setState({ persistentWineries: [cachedBasic] });

    mockRpc.mockResolvedValueOnce({
      data: [
        {
          id: 402,
          google_place_id: 'ChIJ_deadlocked_empty',
          name: cachedBasic.name,
          latitude: cachedBasic.latitude,
          longitude: cachedBasic.longitude,
          enrichment_tier: 'enriched',
          last_enriched_at: freshTimestamp,
          opening_hours: {},
          opening_hours_status: null,
          reviews: [{ author_name: 'A', rating: 5, text: 'Great', time: 1, relative_time_description: 'now' }],
          user_rating_count: 15,
          generative_summary: 'Summary',
          vibe_tags: ['Scenic'],
          visits: [],
        },
      ],
      error: null,
    });
    mockInvoke.mockResolvedValueOnce({
      data: {
        id: 402,
        google_place_id: 'ChIJ_deadlocked_empty',
        name: cachedBasic.name,
        latitude: cachedBasic.latitude,
        longitude: cachedBasic.longitude,
        enrichment_tier: 'enriched',
        last_enriched_at: freshTimestamp,
        opening_hours: { weekday_text: ['Tue: 11am-6pm'] },
        opening_hours_status: 'available',
        reviews: [{ author_name: 'A', rating: 5, text: 'Great', time: 1, relative_time_description: 'now' }],
        user_rating_count: 15,
        generative_summary: 'Summary',
        vibe_tags: ['Scenic'],
      },
      error: null,
    });

    const healedEmpty = await useWineryStore.getState().ensureWineryDetails(deadlockedEmptyId);
    expect(mockInvoke).toHaveBeenCalledTimes(1);
    expect(mockInvoke).toHaveBeenCalledWith('get-winery-details', { body: { placeId: 'ChIJ_deadlocked_empty' } });
    expect(healedEmpty?.openingHours?.weekday_text).toEqual(['Tue: 11am-6pm']);
    expect(healedEmpty?.opening_hours_status).toBe('available');
  });

  it('avoids re-enrichment loops for fresh confirmed opening_hours_status unlisted wineries on cached and DB paths', async () => {
    const freshTimestamp = new Date().toISOString();
    const unlistedCachedId = requirePlaceId('ChIJ_unlisted_cached');
    const cachedUnlisted: Winery = {
      ...createMockWinery(),
      id: unlistedCachedId,
      dbId: requireDbId(403),
      enrichment_tier: 'enriched',
      last_enriched_at: freshTimestamp,
      openingHours: null,
      opening_hours_status: 'unlisted',
      reviews: [],
      userRatingCount: 18,
      generative_summary: 'Hunt Country Vineyards overview.',
      vibe_tags: ['Organic'],
    };
    useWineryStore.setState({ persistentWineries: [cachedUnlisted] });

    const cachedResult = await useWineryStore.getState().ensureWineryDetails(unlistedCachedId);
    expect(mockRpc).not.toHaveBeenCalled();
    expect(mockInvoke).not.toHaveBeenCalled();
    expect(cachedResult?.opening_hours_status).toBe('unlisted');
    expect(cachedResult?.openingHours).toBeNull();

    const unlistedDbId = requirePlaceId('ChIJ_unlisted_db');
    const basicMarker: Winery = {
      ...createMockWinery(),
      id: unlistedDbId,
      dbId: requireDbId(404),
      enrichment_tier: 'basic',
      openingHours: null,
      opening_hours_status: null,
    };
    useWineryStore.setState({ persistentWineries: [basicMarker] });

    mockRpc.mockResolvedValueOnce({
      data: [
        {
          id: 404,
          google_place_id: 'ChIJ_unlisted_db',
          name: basicMarker.name,
          latitude: basicMarker.latitude,
          longitude: basicMarker.longitude,
          enrichment_tier: 'enriched',
          last_enriched_at: freshTimestamp,
          opening_hours: null,
          opening_hours_status: 'unlisted',
          reviews: [],
          user_rating_count: 18,
          generative_summary: 'Overview',
          vibe_tags: ['Scenic'],
          visits: [],
        },
      ],
      error: null,
    });

    await useWineryStore.getState().ensureWineryDetails(unlistedDbId);
    expect(mockRpc).toHaveBeenCalledTimes(1);
    expect(mockRpc).toHaveBeenCalledWith('get_winery_details_by_id', { p_winery_id: 404 });
    expect(mockInvoke).not.toHaveBeenCalled();
    expect(useWineryStore.getState().getWinery('ChIJ_unlisted_db')?.opening_hours_status).toBe('unlisted');
  });

  it('recognizes periods-only 24/7 openingHours without weekday_text as resolved', async () => {
    const periodsOnlyId = requirePlaceId('ChIJ_periods_247');
    const cachedPeriodsOnly: Winery = {
      ...createMockWinery(),
      id: periodsOnlyId,
      dbId: requireDbId(405),
      enrichment_tier: 'enriched',
      last_enriched_at: new Date().toISOString(),
      openingHours: { periods: [{ open: { day: 0, hour: 0, minute: 0 } }] },
      opening_hours_status: 'available',
      reviews: [],
      userRatingCount: 20,
      generative_summary: 'Always open tasting kiosk.',
      vibe_tags: ['Self Guided'],
    };
    useWineryStore.setState({ persistentWineries: [cachedPeriodsOnly] });

    const result = await useWineryStore.getState().ensureWineryDetails(periodsOnlyId);
    expect(mockRpc).not.toHaveBeenCalled();
    expect(mockInvoke).not.toHaveBeenCalled();
    expect(result?.openingHours?.periods).toEqual([{ open: { day: 0, hour: 0, minute: 0 } }]);
  });

  it('deduplicates concurrent foreground ensureWineryDetails calls for the same placeId and cleans up on settlement', async () => {
    const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const concurrentId = requirePlaceId('ChIJ_concurrent_fg');
    const basicWinery: Winery = {
      ...createMockWinery(),
      id: concurrentId,
      dbId: requireDbId(406),
      enrichment_tier: 'basic',
      openingHours: null,
    };
    useWineryStore.setState({ persistentWineries: [basicWinery] });

    const deferredRpc = createDeferred<{ data: Array<Record<string, unknown>>; error: null }>();
    const deferredInvoke = createDeferred<{ data: Record<string, unknown>; error: null }>();

    mockRpc.mockReturnValueOnce(deferredRpc.promise);
    mockInvoke.mockReturnValueOnce(deferredInvoke.promise);

    const p1 = useWineryStore.getState().ensureWineryDetails(concurrentId);
    const p2 = useWineryStore.getState().ensureWineryDetails(concurrentId);

    deferredRpc.resolve({
      data: [
        {
          id: 406,
          google_place_id: 'ChIJ_concurrent_fg',
          name: basicWinery.name,
          latitude: basicWinery.latitude,
          longitude: basicWinery.longitude,
          enrichment_tier: 'basic',
          opening_hours: null,
          visits: [],
        },
      ],
      error: null,
    });
    deferredInvoke.resolve({
      data: {
        id: 406,
        google_place_id: 'ChIJ_concurrent_fg',
        name: basicWinery.name,
        latitude: basicWinery.latitude,
        longitude: basicWinery.longitude,
        enrichment_tier: 'enriched',
        opening_hours: { weekday_text: ['Wed: 10am-5pm'] },
        opening_hours_status: 'available',
      },
      error: null,
    });

    const [r1, r2] = await Promise.all([p1, p2]);
    expect(mockRpc).toHaveBeenCalledTimes(1);
    expect(mockInvoke).toHaveBeenCalledTimes(1);
    expect(r1?.openingHours?.weekday_text).toEqual(['Wed: 10am-5pm']);
    expect(r1?.opening_hours_status).toBe('available');
    expect(r2?.openingHours?.weekday_text).toEqual(['Wed: 10am-5pm']);
    expect(r2?.opening_hours_status).toBe('available');

    mockRpc.mockClear();
    mockInvoke.mockClear();

    const retryId = requirePlaceId('ChIJ_concurrent_retry');
    useWineryStore.setState({
      persistentWineries: [
        {
          ...createMockWinery(),
          id: retryId,
          dbId: requireDbId(409),
          enrichment_tier: 'basic',
          openingHours: null,
        },
      ],
    });
    mockRpc.mockResolvedValue({ data: [], error: null });
    mockInvoke.mockRejectedValueOnce(new Error('Transient failure'));
    await useWineryStore.getState().ensureWineryDetails(retryId);
    expect(mockInvoke).toHaveBeenCalledTimes(1);

    mockInvoke.mockResolvedValueOnce({
      data: {
        id: 409,
        google_place_id: 'ChIJ_concurrent_retry',
        name: 'Retry Winery',
        latitude: 42.7,
        longitude: -76.9,
        enrichment_tier: 'enriched',
        opening_hours: { weekday_text: ['Thu: 10am-5pm'] },
        opening_hours_status: 'available',
      },
      error: null,
    });
    const retried = await useWineryStore.getState().ensureWineryDetails(retryId);
    expect(mockInvoke).toHaveBeenCalledTimes(2);
    expect(retried?.opening_hours_status).toBe('available');

    consoleErrorSpy.mockRestore();
  });

  it('only clears loadingWineryId when it still matches the finishing placeId', async () => {
    const idA = requirePlaceId('ChIJ_race_A');
    const idB = requirePlaceId('ChIJ_race_B');

    useWineryStore.setState({
      persistentWineries: [
        {
          ...createMockWinery(),
          id: idA,
          dbId: requireDbId(407),
          name: 'Winery A',
          enrichment_tier: 'basic',
          openingHours: null,
        },
        {
          ...createMockWinery(),
          id: idB,
          dbId: requireDbId(408),
          name: 'Winery B',
          enrichment_tier: 'basic',
          openingHours: null,
        },
      ],
    });

    const deferredA = createDeferred<{ data: Record<string, unknown>; error: null }>();
    const deferredB = createDeferred<{ data: Record<string, unknown>; error: null }>();

    mockRpc.mockImplementation(async (fnName: string, params?: { p_winery_id?: number }) => {
      if (fnName === 'get_winery_details_by_id' && params?.p_winery_id === 407) {
        return {
          data: [{ id: 407, google_place_id: 'ChIJ_race_A', name: 'Winery A', latitude: 42.6, longitude: -76.9, enrichment_tier: 'basic', opening_hours: null, visits: [] }],
          error: null,
        };
      }
      if (fnName === 'get_winery_details_by_id' && params?.p_winery_id === 408) {
        return {
          data: [{ id: 408, google_place_id: 'ChIJ_race_B', name: 'Winery B', latitude: 42.7, longitude: -76.8, enrichment_tier: 'basic', opening_hours: null, visits: [] }],
          error: null,
        };
      }
      return { data: [], error: null };
    });

    mockInvoke.mockImplementation((fnName: string, options?: { body?: { placeId?: string } }) => {
      if (fnName === 'get-winery-details' && options?.body?.placeId === 'ChIJ_race_A') {
        return deferredA.promise;
      }
      if (fnName === 'get-winery-details' && options?.body?.placeId === 'ChIJ_race_B') {
        return deferredB.promise;
      }
      return Promise.resolve({ data: null, error: null });
    });

    const promiseA = useWineryStore.getState().ensureWineryDetails(idA);
    await Promise.resolve();
    await Promise.resolve();
    expect(useWineryStore.getState().loadingWineryId).toBe('ChIJ_race_A');

    const promiseB = useWineryStore.getState().ensureWineryDetails(idB);
    await Promise.resolve();
    await Promise.resolve();
    expect(useWineryStore.getState().loadingWineryId).toBe('ChIJ_race_B');

    deferredA.resolve({
      data: {
        id: 407,
        google_place_id: 'ChIJ_race_A',
        name: 'Winery A',
        latitude: 42.6,
        longitude: -76.9,
        enrichment_tier: 'enriched',
        opening_hours: { weekday_text: ['Mon: 10am-5pm'] },
        opening_hours_status: 'available',
      },
      error: null,
    });
    await promiseA;
    expect(useWineryStore.getState().loadingWineryId).toBe('ChIJ_race_B');

    deferredB.resolve({
      data: {
        id: 408,
        google_place_id: 'ChIJ_race_B',
        name: 'Winery B',
        latitude: 42.7,
        longitude: -76.8,
        enrichment_tier: 'enriched',
        opening_hours: { weekday_text: ['Tue: 10am-5pm'] },
        opening_hours_status: 'available',
      },
      error: null,
    });
    await promiseB;
    expect(useWineryStore.getState().loadingWineryId).toBeNull();
  });

  it('does not wedge inFlightForegroundDetails when ensureWineryDetails throws synchronously before the first await', async () => {
    const consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    const syncFailId = requirePlaceId('ChIJ_sync_throw_recovery');
    useWineryStore.setState({
      persistentWineries: [
        {
          ...createMockWinery(),
          id: syncFailId,
          dbId: requireDbId(410),
          enrichment_tier: 'basic',
          openingHours: null,
        },
      ],
    });

    jest.mocked(createClient).mockImplementationOnce(() => {
      throw new Error('Synchronous Supabase init error');
    });

    try {
      const firstResult = await useWineryStore.getState().ensureWineryDetails(syncFailId);
      expect(firstResult?.id).toBe(syncFailId);
      expect(useWineryStore.getState().loadingWineryId).toBeNull();

      mockRpc.mockResolvedValueOnce({ data: [], error: null });
      mockInvoke.mockResolvedValueOnce({
        data: {
          id: 410,
          google_place_id: 'ChIJ_sync_throw_recovery',
          name: 'Recovered Winery',
          latitude: 42.6,
          longitude: -76.9,
          enrichment_tier: 'enriched',
          opening_hours: { weekday_text: ['Fri: 11am-6pm'] },
          opening_hours_status: 'available',
        },
        error: null,
      });

      const recovered = await useWineryStore.getState().ensureWineryDetails(syncFailId);
      expect(mockInvoke).toHaveBeenCalledTimes(1);
      expect(recovered?.opening_hours_status).toBe('available');
      expect(recovered?.openingHours?.weekday_text).toEqual(['Fri: 11am-6pm']);
    } finally {
      consoleErrorSpy.mockRestore();
    }
  });
});