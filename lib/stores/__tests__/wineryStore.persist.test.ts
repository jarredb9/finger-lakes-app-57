import { act } from '@testing-library/react';
import { useWineryStore } from '../wineryStore';
import { Winery, GooglePlaceId, toGooglePlaceId } from '@/lib/types';
import { createMockWinery } from '@/lib/test-utils/fixtures';

// Mock idb-keyval for storage interaction
jest.mock('idb-keyval', () => ({
  get: jest.fn(),
  set: jest.fn(),
  del: jest.fn(),
  setMany: jest.fn(),
}));

// Mock Supabase client & utils to isolate store persistence
const mockRpc = jest.fn().mockResolvedValue({ data: [], error: null });
const mockInvoke = jest.fn().mockResolvedValue({ data: null, error: null });

(globalThis as any)._WINERY_MOCKS = {
  mockRpc,
  mockInvoke,
};

jest.mock('@/utils/supabase/client', () => ({
  createClient: jest.fn(() => ({
    rpc: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockRpc(...args),
    functions: {
      invoke: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockInvoke(...args),
    },
    from: jest.fn(() => ({
      select: jest.fn(() => ({
        eq: jest.fn(() => ({
          maybeSingle: jest.fn().mockResolvedValue({ data: null, error: null }),
          single: jest.fn().mockResolvedValue({ data: null, error: null }),
        })),
      })),
    })),
  })),
}));

jest.mock('@/lib/utils', () => {
  const actual = jest.requireActual('@/lib/utils');
  return {
    ...actual,
    invokeFunction: (...args: any[]) => (globalThis as any)._WINERY_MOCKS.mockInvoke(...args),
  };
});

describe('WineryStore Persistence & Version 3 Migration', () => {
  const { get: mockGet } = require('idb-keyval');

  beforeEach(() => {
    act(() => {
      useWineryStore.getState().reset();
    });
    jest.clearAllMocks();
    delete (process.env as any).NEXT_PUBLIC_IS_E2E;
  });

  describe('Persist Options Configuration', () => {
    it('configures Zustand persist with version 3', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      expect(persistOptions.version).toBe(3);
    });

    it('defines a custom migrate callback in persist options', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      expect(typeof persistOptions.migrate).toBe('function');
    });
  });

  describe('Selective Migration Function (v0/v1 -> v2)', () => {
    const validEnrichedWinery: Winery = {
      ...createMockWinery({ id: 'winery-enriched-valid' as any, name: 'Valid Enriched Winery' }),
      enrichment_tier: 'enriched',
      openingHours: {
        weekday_text: ['Monday: 10:00 AM – 5:00 PM'],
        periods: [{ open: { day: 1, hour: 10, minute: 0 }, close: { day: 1, hour: 17, minute: 0 } }],
      },
    };

    const corruptEnrichedWineryNullHours: Winery = {
      ...createMockWinery({ id: 'winery-corrupt-null-hours' as any, name: 'Corrupt Null Hours' }),
      enrichment_tier: 'enriched',
      openingHours: null,
    };

    const corruptEnrichedWineryUndefinedHours: Winery = {
      ...createMockWinery({ id: 'winery-corrupt-undef-hours' as any, name: 'Corrupt Undefined Hours' }),
      enrichment_tier: 'enriched',
      openingHours: undefined,
    };

    const corruptFullWineryNullHours: Winery = {
      ...createMockWinery({ id: 'winery-corrupt-full-tier' as any, name: 'Corrupt Full Tier' }),
      enrichment_tier: 'full',
      openingHours: null,
    };

    const basicMapMarkerWinery: Winery = {
      ...createMockWinery({ id: 'winery-basic-marker' as any, name: 'Basic Marker' }),
      enrichment_tier: 'basic',
      openingHours: null, // Basic markers legitimately do not have hours yet
      latitude: 42.501,
      longitude: -76.852,
    };

    const unEnrichedMarkerWinery: Winery = {
      ...createMockWinery({ id: 'winery-unenriched-marker' as any, name: 'Unenriched Pin' }),
      enrichment_tier: undefined,
      openingHours: null,
      latitude: 42.450,
      longitude: -76.900,
    };

    const malformedRecord = {
      id: '',
      name: undefined,
      latitude: 'invalid-coordinate',
    } as any;

    it('purges corrupt enriched records lacking openingHours while preserving basic map marker records and valid enriched records', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      const oldState = {
        persistentWineries: [
          validEnrichedWinery,
          corruptEnrichedWineryNullHours,
          corruptEnrichedWineryUndefinedHours,
          corruptFullWineryNullHours,
          basicMapMarkerWinery,
          unEnrichedMarkerWinery,
          malformedRecord,
        ],
      };

      const migrated = persistOptions.migrate(oldState, 0);

      expect(migrated.persistentWineries).toBeDefined();
      const ids = migrated.persistentWineries.map((w: Winery) => w.id);

      // Enriched records lacking hours must be purged
      expect(ids).not.toContain('winery-corrupt-null-hours');
      expect(ids).not.toContain('winery-corrupt-undef-hours');
      expect(ids).not.toContain('winery-corrupt-full-tier');
      expect(ids).not.toContain('');

      // Valid enriched and offline basic markers must be preserved
      expect(ids).toContain('winery-enriched-valid');
      expect(ids).toContain('winery-basic-marker');
      expect(ids).toContain('winery-unenriched-marker');
      expect(migrated.persistentWineries).toHaveLength(3);
    });

    it('skips v1->v2 structural corruption purge when incoming version is 2 while running v2->v3 amenity healing', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      const poisonedBasicMarker: Winery = {
        ...basicMapMarkerWinery,
        allows_dogs: false,
      };
      const currentState = {
        persistentWineries: [corruptEnrichedWineryNullHours, poisonedBasicMarker],
      };

      const migrated = persistOptions.migrate(currentState, 2);

      expect(migrated.persistentWineries).toHaveLength(2);
      const ids = migrated.persistentWineries.map((w: Winery) => w.id);
      expect(ids).toContain('winery-corrupt-null-hours');
      expect(ids).toContain('winery-basic-marker');

      const healedBasic = migrated.persistentWineries.find((w: Winery) => w.id === 'winery-basic-marker');
      expect(healedBasic?.allows_dogs).toBeNull();
    });
  });

  describe('Version 3 Migration Function (v2 -> v3) - Amenity Tri-State Healing', () => {
    it('heals poisoned false and undefined amenities to null when migrating from version 2 while preserving true, null, and non-amenity state', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      const poisonedWinery: Winery = {
        ...createMockWinery({
          id: 'toast-winery-place-id' as any,
          dbId: 15504 as any,
          name: 'Toast Winery',
          latitude: 42.5512,
          longitude: -76.8934,
          rating: 4.7,
          last_enriched_at: '2026-03-10T12:00:00.000Z',
          isFavorite: true,
          onWishlist: true,
          userVisited: true,
          favoriteIsPrivate: true,
          wishlistIsPrivate: true,
        }),
        enrichment_tier: 'enriched',
        openingHours: { weekday_text: ['Friday: 11:00 AM – 6:00 PM'] },
        allows_dogs: false,
        has_ev_charging: false,
        serves_wine: false,
        good_for_children: false,
        outdoor_seating: false,
      };

      const mixedWinery = {
        ...createMockWinery({
          id: 'mixed-amenities-winery' as any,
          dbId: 15505 as any,
          name: 'Mixed Amenities Winery',
        }),
        allows_dogs: true,
        has_ev_charging: undefined,
        serves_wine: true,
        good_for_children: null,
        outdoor_seating: undefined,
      } as unknown as Winery;

      const migrated = persistOptions.migrate(
        { persistentWineries: [poisonedWinery, mixedWinery] },
        2
      );

      expect(migrated.persistentWineries).toHaveLength(2);

      const healedToast = migrated.persistentWineries[0];
      expect(healedToast.allows_dogs).toBeNull();
      expect(healedToast.has_ev_charging).toBeNull();
      expect(healedToast.serves_wine).toBeNull();
      expect(healedToast.good_for_children).toBeNull();
      expect(healedToast.outdoor_seating).toBeNull();

      // Verify all non-amenity metadata and user collection/privacy flags remain intact
      expect(healedToast.dbId).toBe(15504);
      expect(healedToast.latitude).toBe(42.5512);
      expect(healedToast.longitude).toBe(-76.8934);
      expect(healedToast.rating).toBe(4.7);
      expect(healedToast.last_enriched_at).toBe('2026-03-10T12:00:00.000Z');
      expect(healedToast.isFavorite).toBe(true);
      expect(healedToast.onWishlist).toBe(true);
      expect(healedToast.userVisited).toBe(true);
      expect(healedToast.favoriteIsPrivate).toBe(true);
      expect(healedToast.wishlistIsPrivate).toBe(true);

      const healedMixed = migrated.persistentWineries[1];
      expect(healedMixed.allows_dogs).toBe(true);
      expect(healedMixed.has_ev_charging).toBeNull();
      expect(healedMixed.serves_wine).toBe(true);
      expect(healedMixed.good_for_children).toBeNull();
      expect(healedMixed.outdoor_seating).toBeNull();
    });

    it('chains v0/v1 -> v2 -> v3 migration by purging corrupt enriched records and healing amenities on surviving records', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      const validPoisonedWinery: Winery = {
        ...createMockWinery({ id: 'winery-valid-poisoned' as any, name: 'Valid Poisoned Winery' }),
        enrichment_tier: 'enriched',
        openingHours: { weekday_text: ['Mon: 10:00 AM – 5:00 PM'] },
        allows_dogs: false,
        has_ev_charging: true,
        serves_wine: false,
        good_for_children: false,
        outdoor_seating: true,
      };
      const corruptEnrichedWinery: Winery = {
        ...createMockWinery({ id: 'winery-corrupt-no-hours' as any, name: 'Corrupt Enriched Winery' }),
        enrichment_tier: 'enriched',
        openingHours: null,
        allows_dogs: false,
      };

      const migratedFromV1 = persistOptions.migrate(
        { persistentWineries: [validPoisonedWinery, corruptEnrichedWinery] },
        1
      );

      expect(migratedFromV1.persistentWineries).toHaveLength(1);
      const survivor = migratedFromV1.persistentWineries[0];
      expect(survivor.id).toBe('winery-valid-poisoned');
      expect(survivor.allows_dogs).toBeNull();
      expect(survivor.has_ev_charging).toBe(true);
      expect(survivor.serves_wine).toBeNull();
      expect(survivor.good_for_children).toBeNull();
      expect(survivor.outdoor_seating).toBe(true);
    });

    it('leaves version 3 state completely unmodified to preserve legitimate post-v3 false amenities', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();
      const verifiedV3Winery: Winery = {
        ...createMockWinery({ id: 'winery-v3-verified' as any, name: 'Verified V3 Winery' }),
        enrichment_tier: 'enriched',
        openingHours: { weekday_text: ['Sat: 11:00 AM – 5:00 PM'] },
        allows_dogs: false,
        has_ev_charging: false,
        serves_wine: true,
        good_for_children: false,
        outdoor_seating: false,
      };
      const v3State = {
        persistentWineries: [verifiedV3Winery],
      };

      const migrated = persistOptions.migrate(v3State, 3);

      expect(migrated).toBe(v3State);
      expect(migrated.persistentWineries[0].allows_dogs).toBe(false);
      expect(migrated.persistentWineries[0].has_ev_charging).toBe(false);
      expect(migrated.persistentWineries[0].serves_wine).toBe(true);
      expect(migrated.persistentWineries[0].good_for_children).toBe(false);
      expect(migrated.persistentWineries[0].outdoor_seating).toBe(false);
    });

    it('handles missing or non-array persistentWineries gracefully without throwing', () => {
      const persistOptions = (useWineryStore as any).persist.getOptions();

      expect(() => persistOptions.migrate(null, 2)).not.toThrow();
      expect(persistOptions.migrate(null, 2)).toBeNull();

      expect(() => persistOptions.migrate(undefined, 2)).not.toThrow();
      expect(persistOptions.migrate(undefined, 2)).toBeUndefined();

      const emptyObj = {};
      expect(() => persistOptions.migrate(emptyObj, 2)).not.toThrow();
      expect(persistOptions.migrate(emptyObj, 2)).toBe(emptyObj);

      const nonArrayState = { persistentWineries: 'not-an-array' };
      expect(() => persistOptions.migrate(nonArrayState, 2)).not.toThrow();
      expect(persistOptions.migrate(nonArrayState, 2)).toBe(nonArrayState);
    });
  });

  describe('End-to-End IndexedDB Rehydration Migration', () => {
    it('selectively purges corrupt cache on store rehydrate from version 0 storage payload', async () => {
      const validWinery = createMockWinery({
        id: 'winery-keep' as any,
        name: 'Keep Winery',
        openingHours: { weekday_text: ['Mon: Open'] },
        enrichment_tier: 'enriched',
      });

      const corruptWinery = createMockWinery({
        id: 'winery-purge' as any,
        name: 'Purge Winery',
        openingHours: null,
        enrichment_tier: 'enriched',
      });

      const basicWinery = createMockWinery({
        id: 'winery-basic' as any,
        name: 'Basic Winery Pin',
        openingHours: null,
        enrichment_tier: 'basic',
        latitude: 42.6,
        longitude: -76.9,
      });

      (mockGet as jest.Mock).mockResolvedValue(
        JSON.stringify({
          state: {
            persistentWineries: [validWinery, corruptWinery, basicWinery],
          },
          version: 0,
        })
      );

      await useWineryStore.persist.rehydrate();

      const persistent = useWineryStore.getState().persistentWineries;
      const ids = persistent.map((w) => w.id);

      expect(ids).toContain('winery-keep');
      expect(ids).toContain('winery-basic');
      expect(ids).not.toContain('winery-purge');
    });

    it('heals poisoned false amenities to null on store rehydrate from version 2 storage payload while preserving user flags', async () => {
      const poisonedWinery = createMockWinery({
        id: 'toast-winery-v2' as any,
        dbId: 15504 as any,
        name: 'Toast Winery',
        openingHours: { weekday_text: ['Sat: 11:00 AM – 5:00 PM'] },
        enrichment_tier: 'enriched',
        allows_dogs: false,
        has_ev_charging: false,
        serves_wine: false,
        good_for_children: false,
        outdoor_seating: false,
        isFavorite: true,
        onWishlist: true,
        userVisited: true,
        favoriteIsPrivate: true,
        wishlistIsPrivate: false,
      });

      (mockGet as jest.Mock).mockResolvedValue(
        JSON.stringify({
          state: {
            persistentWineries: [poisonedWinery],
          },
          version: 2,
        })
      );

      await useWineryStore.persist.rehydrate();

      const persistent = useWineryStore.getState().persistentWineries;
      expect(persistent).toHaveLength(1);

      const rehydrated = persistent[0];
      expect(rehydrated.id).toBe('toast-winery-v2');
      expect(rehydrated.allows_dogs).toBeNull();
      expect(rehydrated.has_ev_charging).toBeNull();
      expect(rehydrated.serves_wine).toBeNull();
      expect(rehydrated.good_for_children).toBeNull();
      expect(rehydrated.outdoor_seating).toBeNull();
      expect(rehydrated.isFavorite).toBe(true);
      expect(rehydrated.onWishlist).toBe(true);
      expect(rehydrated.userVisited).toBe(true);
      expect(rehydrated.favoriteIsPrivate).toBe(true);
      expect(rehydrated.wishlistIsPrivate).toBe(false);
    });
  });

  describe('Tri-State opening_hours_status Retention in Migration (Issue #75 / ADR-0015)', () => {
    function requirePlaceId(raw: string): GooglePlaceId {
      const id = toGooglePlaceId(raw);
      if (!id) {
        throw new Error(`Invalid test GooglePlaceId: ${raw}`);
      }
      return id;
    }

    function hasPersistentWineries(value: unknown): value is { persistentWineries: Winery[] } {
      if (typeof value !== 'object' || value === null || Array.isArray(value)) {
        return false;
      }
      if (!('persistentWineries' in value)) {
        return false;
      }
      return Array.isArray(value.persistentWineries);
    }

    it('retains enriched and full records with opening_hours_status unlisted while purging corrupt v0/v1 records', async () => {
      const persistOptions = useWineryStore.persist.getOptions();
      expect(persistOptions.version).toBe(3);
      expect(typeof persistOptions.migrate).toBe('function');

      const unlistedEnriched: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_unlisted_enriched'),
        enrichment_tier: 'enriched',
        openingHours: null,
        opening_hours_status: 'unlisted',
        allows_dogs: false,
      });
      const unlistedFull: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_unlisted_full'),
        enrichment_tier: 'full',
        openingHours: null,
        opening_hours_status: 'unlisted',
      });
      const validPeriodsOnly: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_periods_only'),
        enrichment_tier: 'enriched',
        openingHours: { periods: [{ open: { day: 0, hour: 0, minute: 0 } }] },
        opening_hours_status: 'available',
      });
      const corruptNullStatus: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_corrupt_null'),
        enrichment_tier: 'enriched',
        openingHours: null,
        opening_hours_status: null,
      });
      const corruptOmittedStatus: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_corrupt_omitted'),
        enrichment_tier: 'enriched',
        openingHours: null,
      });
      const corruptEmptyHours: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_corrupt_empty'),
        enrichment_tier: 'full',
        openingHours: {},
        opening_hours_status: null,
      });

      const fixtures: Winery[] = [
        unlistedEnriched,
        unlistedFull,
        validPeriodsOnly,
        corruptNullStatus,
        corruptOmittedStatus,
        corruptEmptyHours,
      ];

      if (typeof persistOptions.migrate === 'function') {
        for (const sourceVersion of [1, 0]) {
          const migrated: unknown = await persistOptions.migrate(
            { persistentWineries: fixtures },
            sourceVersion
          );
          expect(hasPersistentWineries(migrated)).toBe(true);
          if (hasPersistentWineries(migrated)) {
            const ids = migrated.persistentWineries.map((winery) => winery.id);
            expect(migrated.persistentWineries).toHaveLength(3);
            expect(ids).toEqual(
              expect.arrayContaining([
                'ChIJ_v1_unlisted_enriched',
                'ChIJ_v1_unlisted_full',
                'ChIJ_v1_periods_only',
              ])
            );
            expect(ids).not.toContain('ChIJ_v1_corrupt_null');
            expect(ids).not.toContain('ChIJ_v1_corrupt_omitted');
            expect(ids).not.toContain('ChIJ_v1_corrupt_empty');

            const retainedUnlisted = migrated.persistentWineries.find(
              (winery) => winery.id === 'ChIJ_v1_unlisted_enriched'
            );
            expect(retainedUnlisted?.opening_hours_status).toBe('unlisted');
            expect(retainedUnlisted?.openingHours).toBeNull();
            expect(retainedUnlisted?.allows_dogs).toBeNull();
          }
        }
      }
    });

    it('rehydrates a version 1 IndexedDB payload retaining confirmed unlisted enriched wineries while purging corrupt records', async () => {
      const unlistedEnriched: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_unlisted_enriched'),
        enrichment_tier: 'enriched',
        openingHours: null,
        opening_hours_status: 'unlisted',
      });
      const corruptNullStatus: Winery = createMockWinery({
        id: requirePlaceId('ChIJ_v1_corrupt_null'),
        enrichment_tier: 'enriched',
        openingHours: null,
        opening_hours_status: null,
      });

      (mockGet as jest.Mock).mockResolvedValue(
        JSON.stringify({
          state: {
            persistentWineries: [unlistedEnriched, corruptNullStatus],
          },
          version: 1,
        })
      );

      await useWineryStore.persist.rehydrate();

      const persistent = useWineryStore.getState().persistentWineries;
      expect(persistent).toHaveLength(1);
      expect(persistent[0].id).toBe('ChIJ_v1_unlisted_enriched');
      expect(persistent[0].opening_hours_status).toBe('unlisted');
    });
  });
});
